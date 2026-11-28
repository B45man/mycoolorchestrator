import base64
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
WORKFLOWS = {
    "orchestrate": HOME / "workflow" / "orchestrate.yml",
    "revise": HOME / "workflow" / "revise.yml",
    "fix": HOME / "workflow" / "fix.yml",
    "constitution": HOME / "workflow" / "constitution.yml",
}
VERIFY_TIMEOUT_SECONDS = 900
VERIFY_BUDGET_SECONDS = 1700
COMMAND_NOT_FOUND = 127
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
VERIFY_WRAPPER = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$PSStyle.OutputRendering = 'PlainText'
try {{
{command}
}} catch [System.Management.Automation.CommandNotFoundException] {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit {not_found}
}}
exit $LASTEXITCODE
"""
PHASE_HEADING = re.compile(r"^#{2,3}\s+(Phase\b.*|Convergence\b.*)$", re.IGNORECASE)
TASK_LINE = re.compile(r"^\s*-\s+\[( |x|X)\]\s+(.*)$")
VERIFY_BLOCK = re.compile(r"```verify\s*\n(.*?)```", re.DOTALL)
TEMPLATE_TOKENS = re.compile(
    r"\[(PROJECT_NAME|PRINCIPLE_\d+_NAME|PRINCIPLE_\d+_DESCRIPTION|SECTION_\d+_NAME|SECTION_\d+_CONTENT"
    r"|CONSTITUTION_VERSION|RATIFICATION_DATE|LAST_AMENDED_DATE|GOVERNANCE_RULES)\]"
)
AZURE_DEVOPS_HOST = re.compile(r"(^|[@/.])(dev\.azure\.com|[\w-]+\.visualstudio\.com)[:/]", re.IGNORECASE)
GITHUB_HOST = re.compile(r"(^|[@/])github\.com[:/]", re.IGNORECASE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
PRIORITY = re.compile(r"\s*\(Priority:[^)]*\)", re.IGNORECASE)
MANUAL_TASK = re.compile(r"\[manual\]", re.IGNORECASE)
PROPOSED_SPLIT = re.compile(r"^#{1,6}\s+Proposed split\b", re.IGNORECASE | re.MULTILINE)
SYNC_IMPACT_REPORT = re.compile(r"<!--(?:(?!-->).)*?Sync Impact Report.*?-->\s*", re.DOTALL | re.IGNORECASE)
SPAWN_MARKER = "=== orchestrate: "
LOG_TAIL_LINES = 30
LOCK_STALE_SECONDS = 3600
SPAWN_GRACE_SECONDS = 120
POINTER = ".specify/feature.json"
SESSION_ENV = (
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
)


class HelperError(Exception):
    pass


def emit(data):
    print(json.dumps(data))


def git(root, *args, check=True, keep_indent=False):
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and result.returncode != 0:
        raise HelperError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    if keep_indent:
        return result.stdout.rstrip()
    return result.stdout.strip()


def read_json(path, default=None):
    if not path.is_file():
        return default
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (PermissionError, ValueError) as error:
            if attempt == 4:
                raise HelperError(f"cannot read {path}: {error}") from error
            time.sleep(0.05)
        except OSError as error:
            raise HelperError(f"cannot read {path}: {error}") from error


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(3).hex()}.tmp")
    staging.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(staging, path)
            return
        except PermissionError:
            if attempt == 4:
                staging.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def runs_dir(root):
    return root / ".specify" / "workflows" / "runs"


def orchestrate_dir(root):
    return root / ".specify" / "orchestrate"


def meta_path(root, run_id):
    return orchestrate_dir(root) / f"{run_id}.json"


def load_meta(root, run_id):
    if not run_id:
        return {}
    return read_json(meta_path(root, run_id), {})


def save_meta(root, run_id, **values):
    meta = load_meta(root, run_id)
    meta.update(values)
    write_json(meta_path(root, run_id), meta)
    return meta


def load_state(root, run_id):
    if not run_id:
        return None
    return read_json(runs_dir(root) / run_id / "state.json")


def relative(root, path):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def pointer_dir(root):
    pointer = read_json(root / ".specify" / "feature.json")
    if not pointer or not pointer.get("feature_directory"):
        raise HelperError(".specify/feature.json has no feature_directory; run speckit.specify first")
    path = Path(pointer["feature_directory"])
    return path if path.is_absolute() else root / path


def feature_dir(root, env):
    meta = load_meta(root, env.get("ORCH_RUN_ID", ""))
    if meta.get("dir"):
        return root / meta["dir"]
    return pointer_dir(root)


def exclude_local_state(root):
    exclude = Path(git(root, "rev-parse", "--git-path", "info/exclude"))
    if not exclude.is_absolute():
        exclude = root / exclude
    prefix = git(root, "rev-parse", "--show-prefix")
    entries = [f"/{prefix}.specify/workflows/runs/", f"/{prefix}.specify/orchestrate/", f"/{prefix}{POINTER}"]
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    missing = [entry for entry in entries if entry not in existing.splitlines()]
    if missing:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            if existing and not existing.endswith("\n"):
                handle.write("\n")
            handle.write("\n".join(missing) + "\n")


def branch_exists(root, branch):
    return bool(git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False))


def switch_branch(root, branch, base="", create=True):
    if git(root, "rev-parse", "--abbrev-ref", "HEAD") == branch:
        return
    if branch_exists(root, branch):
        git(root, "switch", branch)
    elif not create:
        raise HelperError(f"branch {branch} no longer exists")
    elif base:
        git(root, "switch", "-c", branch, base)
    else:
        git(root, "switch", "-c", branch)


def strip_instruction(text, instruction):
    words = instruction.split()
    if not words:
        return text
    pattern = re.compile(r"\s*" + r"\s+".join(re.escape(word) for word in words))
    return pattern.sub("", text)


def action_feature(root, env):
    directory = pointer_dir(root)
    branch = directory.name
    spec = directory / "spec.md"
    instruction = env.get("ORCH_STRIP", "")
    if instruction and spec.is_file():
        text = spec.read_text(encoding="utf-8")
        cleaned = strip_instruction(text, instruction)
        if cleaned != text:
            spec.write_text(cleaned, encoding="utf-8")
    run_id = env.get("ORCH_RUN_ID", "")
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if run_id and current != branch and branch_exists(root, branch) and load_meta(root, run_id).get("branch") != branch:
        raise HelperError(
            f"branch {branch} already exists from an earlier run; delete or rename it (git branch -D {branch}) and retry"
        )
    switch_branch(root, branch, env.get("ORCH_BASE", ""))
    (directory / "orchestrator").mkdir(parents=True, exist_ok=True)
    exclude_local_state(root)
    result = {"dir": relative(root, directory), "branch": branch}
    if env.get("ORCH_RUN_ID"):
        save_meta(root, env["ORCH_RUN_ID"], **result)
    return result


def porcelain_path(line):
    return line[3:].split(" -> ")[-1].strip('"')


def restore_pointer(root):
    if git(root, "ls-files", "--", POINTER) and git(root, "status", "--porcelain", "--", POINTER):
        git(root, "checkout", "--", POINTER)


def dirty_paths(root, untracked="normal"):
    prefix = git(root, "rev-parse", "--show-prefix")
    lines = git(root, "status", "--porcelain", f"--untracked-files={untracked}", "--", ".", keep_indent=True).splitlines()
    result = []
    for line in lines:
        if not line:
            continue
        path = porcelain_path(line)
        if prefix and path.startswith(prefix):
            path = path[len(prefix):]
        if path != POINTER:
            result.append(f"{line[:3]}{path}")
    return result


def inside(path, folder):
    folder = folder.rstrip("/")
    return path.rstrip("/") == folder or path.startswith(folder + "/")


def write_pointer(root, directory):
    path = root / POINTER
    content = json.dumps({"feature_directory": directory}) + "\n"
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def activate(root, run_id, strict=True):
    meta = load_meta(root, run_id)
    if not meta.get("dir"):
        return False
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if current != meta["branch"]:
        if not branch_exists(root, meta["branch"]):
            raise HelperError(f"branch {meta['branch']} of run {run_id} no longer exists")
        entries = [line for line in dirty_paths(root, "all") if not inside(porcelain_path(line), meta["dir"])]
        paths = [porcelain_path(line) for line in entries]
        foreign = foreign_runs(root, paths, run_id)
        if foreign:
            other, folder = next(iter(foreign.items()))
            raise HelperError(
                f"run {other} has uncommitted files in {folder} on {current}; they would move along to "
                f"{meta['branch']}. {set_aside_hint(other, folder)}"
            )
        blocking = [porcelain_path(line) for line in entries if strict or not line.startswith("??")]
        if blocking:
            raise HelperError(
                f"uncommitted or untracked files on {current} ({', '.join(blocking[:5])}) would move along to "
                f"{meta['branch']} and end up in its commits; commit, stash (git stash -u) or remove them first, "
                f"or switch yourself: git switch {meta['branch']}"
            )
        restore_pointer(root)
    switch_branch(root, meta["branch"], create=False)
    write_pointer(root, meta["dir"])
    return True


def set_aside_hint(run_id, folder):
    return (
        f"Approve run {run_id}'s gate (orchestrate next {run_id}) to commit them, or set them aside with "
        f"git stash push -u -- {folder} (delete the folder instead if you drop that run)."
    )


def foreign_runs(root, paths, run_id=None):
    found = {}
    directory = orchestrate_dir(root)
    if not directory.is_dir():
        return found
    for path in directory.glob("*.json"):
        if path.stem == run_id:
            continue
        try:
            meta = read_json(path, {})
        except HelperError:
            continue
        folder = (meta or {}).get("dir") if isinstance(meta, dict) else None
        if not folder:
            continue
        prefix = folder.rstrip("/") + "/"
        if any(inside(item, folder) or (item.endswith("/") and prefix.startswith(item)) for item in paths):
            found[path.stem] = folder
    return found


def has_proposed_split(text):
    return bool(PROPOSED_SPLIT.search(text))


def clean_constitution(root):
    path = root / ".specify" / "memory" / "constitution.md"
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    cleaned = SYNC_IMPACT_REPORT.sub("", text, count=1)
    if cleaned == text:
        return False
    path.write_text(cleaned, encoding="utf-8")
    return True


def action_constitution(root, env):
    path = root / ".specify" / "memory" / "constitution.md"
    if not path.is_file():
        return {"status": "missing"}
    text = HTML_COMMENT.sub("", path.read_text(encoding="utf-8"))
    if TEMPLATE_TOKENS.search(text):
        return {"status": "template"}
    return {"status": "ok"}


def platform_of(url):
    if AZURE_DEVOPS_HOST.search(url):
        return "azure-devops"
    if GITHUB_HOST.search(url):
        return "github"
    return "unsupported" if url else "none"


def action_repo_check(root, env):
    toplevel = git(root, "rev-parse", "--show-toplevel", check=False)
    if not toplevel:
        return {"repo": False}
    origin = git(root, "remote", "get-url", "origin", check=False)
    name = git(root, "config", "user.name", check=False)
    email = git(root, "config", "user.email", check=False)
    return {
        "repo": True,
        "toplevel": Path(toplevel).resolve().as_posix(),
        "project_root": root.as_posix(),
        "project_is_toplevel": Path(toplevel).resolve() == root,
        "identity": {"name": name, "email": email},
        "identity_ok": bool(name and email),
        "origin": origin,
        "platform": platform_of(origin),
        "dirty": dirty_paths(root),
    }


def action_commit(root, env):
    message = env.get("ORCH_MESSAGE", "").strip()
    if not message:
        raise HelperError("ORCH_MESSAGE is required")
    meta = load_meta(root, env.get("ORCH_RUN_ID", ""))
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if meta.get("branch") and current != meta["branch"]:
        raise HelperError(f"HEAD is on {current}, but this run commits to {meta['branch']}")
    exclude_local_state(root)
    scope = ["--", ".", f":(exclude){POINTER}"]
    git(root, "add", "-A", "--", ".")
    if git(root, "diff", "--cached", "--name-only", "--", POINTER):
        git(root, "reset", "-q", "--", POINTER)
    if not git(root, "diff", "--cached", "--name-only", *scope):
        return {"committed": False}
    git(root, "commit", "-q", "-m", message, *scope)
    return {"committed": True, "sha": git(root, "rev-parse", "--short", "HEAD")}


def action_signoff_checklists(root, env):
    checklists = feature_dir(root, env) / "checklists"
    ticked = 0
    if checklists.is_dir():
        for path in sorted(checklists.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            updated, count = re.subn(r"^(\s*-\s+)\[ \]", r"\1[x]", text, flags=re.MULTILINE)
            if count:
                path.write_text(updated, encoding="utf-8")
                ticked += count
    return {"ticked": ticked}


def parse_tasks(text):
    phases = []
    current = {"phase": "", "open": [], "manual": [], "done": 0}
    for line in text.splitlines():
        heading = PHASE_HEADING.match(line)
        if heading:
            if current["phase"] or current["open"] or current["manual"] or current["done"]:
                phases.append(current)
            current = {"phase": heading.group(1).strip(), "open": [], "manual": [], "done": 0}
            continue
        task = TASK_LINE.match(line)
        if task:
            if task.group(1) != " ":
                current["done"] += 1
            elif MANUAL_TASK.search(task.group(2)):
                current["manual"].append(task.group(2).strip())
            else:
                current["open"].append(task.group(2).strip())
    if current["phase"] or current["open"] or current["manual"] or current["done"]:
        phases.append(current)
    return phases


def manual_tasks(root, env):
    path = feature_dir(root, env) / "tasks.md"
    if not path.is_file():
        return []
    return [task for phase in parse_tasks(path.read_text(encoding="utf-8")) for task in phase["manual"]]


def tasks_file(root, env):
    path = feature_dir(root, env) / "tasks.md"
    if not path.is_file():
        raise HelperError(f"{relative(root, path)} not found; run speckit.tasks first")
    return path


def phase_title(phase):
    title = PRIORITY.sub("", phase)
    title = "".join(char for char in title if char.isascii() or char.isalnum())
    return " ".join(title.split())


def action_next_phase(root, env):
    run_id = env.get("ORCH_RUN_ID", "")
    for phase in parse_tasks(tasks_file(root, env).read_text(encoding="utf-8")):
        if not phase["open"]:
            continue
        name = phase["phase"]
        remaining = len(phase["open"])
        last = load_meta(root, run_id).get("last_phase") or {}
        if run_id and last.get("phase") == name and remaining >= last.get("remaining", remaining + 1):
            raise HelperError(
                f"'{name or 'unphased tasks'}' made no progress: {remaining} task(s) still open after implementing it: "
                + "; ".join(phase["open"])
            )
        if run_id:
            save_meta(root, run_id, last_phase={"phase": name, "remaining": remaining})
        if name:
            return {
                "phase": name,
                "title": phase_title(name),
                "scope": f"the unchecked tasks under the heading '{name}' in tasks.md",
                "remaining": remaining,
            }
        return {
            "phase": "unphased",
            "title": "unphased tasks",
            "scope": "the unchecked tasks in tasks.md that are not under any phase heading",
            "remaining": remaining,
        }
    return {"phase": "", "title": "", "scope": "", "remaining": 0}


def action_open_tasks(root, env):
    phases = parse_tasks(tasks_file(root, env).read_text(encoding="utf-8"))
    open_tasks = [task for phase in phases for task in phase["open"]]
    manual = [task for phase in phases for task in phase["manual"]]
    result = {"count": len(open_tasks), "tasks": open_tasks, "manual": manual}
    if env.get("ORCH_FAIL") == "1" and open_tasks:
        emit(result)
        raise HelperError(f"{len(open_tasks)} task(s) still open: " + "; ".join(open_tasks))
    return result


def verify_commands(root, env):
    plan = feature_dir(root, env) / "plan.md"
    if not plan.is_file():
        raise HelperError(f"{relative(root, plan)} not found; run speckit.plan first")
    commands = []
    for block in VERIFY_BLOCK.findall(plan.read_text(encoding="utf-8")):
        for line in block.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                commands.append(line)
    return commands


def action_check_plan(root, env):
    commands = verify_commands(root, env)
    if not commands:
        raise HelperError("plan.md has no ```verify block with build and test commands")
    return {"commands": commands}


def verify_log_path(root, env):
    run_id = env.get("ORCH_RUN_ID", "")
    return orchestrate_dir(root) / (f"{run_id}-verify.log" if run_id else "verify.log")


def pwsh_args(command):
    script = VERIFY_WRAPPER.format(command=command, not_found=COMMAND_NOT_FOUND)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["pwsh", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-EncodedCommand", encoded]


def kill_tree(process):
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    process.kill()
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def verify_env():
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith(("SPECKIT_", "ORCH_")) and key not in SESSION_ENV
    }
    env.setdefault("MSBUILDDISABLENODEREUSE", "1")
    return env


def run_command(root, command, timeout):
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            pwsh_args(command), cwd=root, env=verify_env(), stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            process.wait(timeout=timeout)
            code = process.returncode
        except subprocess.TimeoutExpired:
            kill_tree(process)
            code = None
        output.seek(0)
        return code, output.read().decode("utf-8", errors="replace")


def action_verify(root, env):
    result = run_verify(root, env, verify_commands(root, env), verify_log_path(root, env))
    if env.get("ORCH_FAIL") == "1" and not result["ok"]:
        emit(result)
        raise HelperError(f"verification failing: {result['failed_command']} (log: {result['log']})")
    return result


def run_verify(root, env, commands, log_path, cwd=None):
    timeout = int(env.get("ORCH_VERIFY_TIMEOUT") or VERIFY_TIMEOUT_SECONDS)
    deadline = time.monotonic() + int(env.get("ORCH_VERIFY_BUDGET") or VERIFY_BUDGET_SECONDS)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    failed = None
    fixable = True
    if not commands:
        failed = "(no verify block in plan.md)"
        fixable = False
        lines.append("plan.md has no ```verify block listing build and test commands.")
    for command in commands:
        remaining = int(deadline - time.monotonic())
        if remaining <= 0:
            lines.append(f"PS> {command}\n(not run: the verify commands together took longer than the step allows)")
            failed = command
            fixable = False
            break
        limit = min(timeout, remaining)
        code, output = run_command(cwd or root, command, limit)
        if code is None:
            lines.append(f"PS> {command}\n(timed out after {limit}s: waiting for input, running in watch mode, or too slow?)\n{output}")
            failed = command
            fixable = False
            break
        lines.append(f"PS> {command}\n(exit {code})\n{output}")
        if code != 0:
            failed = command
            fixable = code != COMMAND_NOT_FOUND
            break
    log_path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "ok": failed is None,
        "fixable": fixable,
        "phase": env.get("ORCH_PHASE", ""),
        "failed_command": failed or "",
        "log": relative(root, log_path),
    }


def verify_on_base(root, base, command, log_path):
    if not base or not command:
        return None
    folder = Path(tempfile.mkdtemp(prefix="orch-base-"))
    checkout = folder / "base"
    try:
        git(root, "worktree", "add", "--detach", str(checkout), base)
        prefix = git(root, "rev-parse", "--show-prefix")
        return run_verify(root, {}, [command], log_path, cwd=checkout / prefix if prefix else checkout)
    except HelperError:
        return None
    finally:
        git(root, "worktree", "remove", "--force", str(checkout), check=False)
        shutil.rmtree(folder, ignore_errors=True)


def pid_alive(pid):
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace"
    )
    return any(len(row) > 1 and row[1] == str(pid) for row in csv.reader(out.stdout.splitlines()))


def tool_settings(tool_id):
    settings = read_json(HOME / "tools.json")
    if tool_id not in settings["tools"]:
        raise HelperError(f"tool must be one of {', '.join(settings['tools'])}")
    return settings["tools"][tool_id]


def stream_log(root, run_id):
    return orchestrate_dir(root) / f"{run_id}-stream.log"


def tail(path, lines=LOG_TAIL_LINES):
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]


def last_launch_tail(path, lines=LOG_TAIL_LINES):
    content = tail(path, 100000)
    starts = [index for index, line in enumerate(content) if line.startswith(SPAWN_MARKER)]
    if starts:
        content = content[starts[-1] + 1:]
    return content[-lines:]


def new_run_id():
    return os.urandom(4).hex()


def workflow_args(name, inputs):
    if name not in WORKFLOWS:
        raise HelperError(f"workflow must be one of {', '.join(WORKFLOWS)}")
    args = ["specify", "workflow", "run", str(WORKFLOWS[name]), "--json"]
    for key, value in inputs.items():
        args += ["--input", f"{key}={value}"]
    return args


def resume_args(run_id, inputs):
    args = ["specify", "workflow", "resume", run_id, "--json"]
    for key, value in inputs.items():
        args += ["--input", f"{key}={value}"]
    return args


def popen_detached(args, **kwargs):
    if os.name != "nt":
        return subprocess.Popen(args, start_new_session=True, **kwargs)
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(args, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:
        return subprocess.Popen(args, creationflags=flags, **kwargs)


def child_env(tool_id, run_id):
    tool = tool_settings(tool_id)
    base = {key: value for key, value in os.environ.items() if key not in SESSION_ENV}
    return {
        **base, **tool.get("headless_env", {}), "SPECKIT_WORKFLOW_RUN_ID": run_id,
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
    }


def spawn(root, args, run_id, tool_id):
    env = child_env(tool_id, run_id)
    executable = shutil.which(args[0]) or args[0]
    log = stream_log(root, run_id)
    log.parent.mkdir(parents=True, exist_ok=True)
    exclude_local_state(root)
    with log.open("ab") as handle:
        handle.write(f"{SPAWN_MARKER}{time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(args[1:4])}\n".encode("utf-8"))
        handle.flush()
        process = popen_detached(
            [executable, *args[1:]], cwd=root, env=env, stdin=subprocess.PIPE, stdout=handle,
            stderr=subprocess.STDOUT,
        )
    process.stdin.close()
    save_meta(root, run_id, pid=process.pid, spawned_at=time.time())
    return process


def run_busy(root, run_id, meta):
    if meta is None or not meta.get("pid"):
        return False
    if time.time() - float(meta.get("spawned_at") or 0) >= SPAWN_GRACE_SECONDS:
        try:
            state = load_state(root, run_id) or {}
        except HelperError:
            state = {"status": "running"}
        if state.get("status") != "running":
            return False
    return pid_alive(meta.get("pid"))


def busy_runs(root, ignore=()):
    busy = []
    directory = orchestrate_dir(root)
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            run_id = path.stem
            if run_id in ignore:
                continue
            try:
                meta = read_json(path, {})
            except HelperError:
                continue
            if not isinstance(meta, dict):
                continue
            if run_busy(root, run_id, meta):
                busy.append(run_id)
    return busy


def lock_path(root):
    return orchestrate_dir(root) / "launch.lock"


def read_lock(path):
    try:
        return path.read_text(encoding="utf-8").strip(), time.time() - path.stat().st_mtime
    except OSError:
        return None, 0


def lock_stale(owner, age):
    if age >= LOCK_STALE_SECONDS:
        return True
    return bool(owner) and not pid_alive(owner)


def clear_stale_lock(path, owner):
    grave = path.with_name(f"launch.stale.{os.getpid()}.{os.urandom(4).hex()}")
    try:
        os.rename(path, grave)
    except FileNotFoundError:
        return
    except OSError as error:
        raise HelperError(f"cannot clear the stale launch lock {path}: {error}") from error
    taken = read_lock(grave)[0]
    if taken != owner:
        try:
            os.link(grave, path)
        except OSError:
            pass
        grave.unlink(missing_ok=True)
        raise HelperError("another orchestrate call is starting a run in this checkout; try again in a moment")
    grave.unlink(missing_ok=True)


@contextmanager
def launch_lock(root):
    path = lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    exclude_local_state(root)
    token = f"{os.getpid()}"
    staging = path.with_name(f"launch.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    staging.write_text(token, encoding="utf-8")
    held = False
    try:
        for _ in range(3):
            try:
                os.link(staging, path)
                held = True
                break
            except FileExistsError:
                owner, age = read_lock(path)
                if owner is None:
                    continue
                if not lock_stale(owner, age):
                    raise HelperError(
                        f"another orchestrate call is starting a run in this checkout; try again in a moment "
                        f"(if none is, delete {path})"
                    )
                clear_stale_lock(path, owner)
        if not held:
            raise HelperError(f"cannot take the launch lock {path}")
    finally:
        staging.unlink(missing_ok=True)
    try:
        yield
    finally:
        for attempt in range(10):
            if read_lock(path)[0] != token:
                break
            try:
                path.unlink()
                break
            except FileNotFoundError:
                break
            except OSError:
                time.sleep(0.1)


def load_meta_safe(root, run_id):
    try:
        meta = load_meta(root, run_id)
    except HelperError:
        return {}
    return meta if isinstance(meta, dict) else {}


def ensure_idle(root, ignore=()):
    busy = busy_runs(root, ignore=ignore)
    if busy:
        raise HelperError(f"run {busy[0]} is still running in this checkout; wait for it, or check it with: orchestrate status")


def recover_run(root, run_id):
    state_path = runs_dir(root) / run_id / "state.json"
    state = read_json(state_path)
    if not state or state.get("status") != "running":
        return False
    pid = load_meta(root, run_id).get("pid")
    if pid_alive(pid):
        raise HelperError(f"run {run_id} is still running (pid {pid})")
    state["status"] = "failed"
    state["error"] = state.get("error") or "Interrupted: the process running this workflow stopped."
    write_json(state_path, state)
    return True


def failed_step(state):
    failures = [
        (key, value) for key, value in (state.get("step_results") or {}).items()
        if isinstance(value, dict) and value.get("status") == "failed" and value.get("type") != "workflow"
    ]
    if not failures:
        return None
    key, value = failures[-1]
    output = value.get("output") or {}
    detail = {"step": key.split(":")[1] if ":" in key else key, "error": value.get("error") or ""}
    stderr = (output.get("stderr") or "").strip()
    if stderr:
        detail["stderr"] = stderr[-2000:]
    stdout = (output.get("stdout") or "").strip()
    if stdout:
        try:
            detail["data"] = json.loads(stdout.splitlines()[0])
        except ValueError:
            detail["stdout_tail"] = stdout[-2000:]
    return detail


def pushed(root, branch):
    return bool(branch) and bool(git(root, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}", check=False))


def run_summary(root, run_id):
    state = load_state(root, run_id)
    if not state:
        return {"run_id": run_id, "status": "unknown", "log_tail": last_launch_tail(stream_log(root, run_id))}
    meta = load_meta(root, run_id)
    inputs = state.get("inputs") or {}
    status = state.get("status")
    summary = {
        "run_id": run_id,
        "status": status,
        "spec": (inputs.get("spec") or "")[:160],
        "dir": meta.get("dir", ""),
        "branch": meta.get("branch", ""),
        "base_branch": inputs.get("base_branch", ""),
        "tool": meta.get("tool", ""),
        "updated_at": state.get("updated_at"),
        "alive": pid_alive(meta.get("pid")) if status == "running" else False,
    }
    if status == "paused":
        summary["gate"] = state.get("current_step_id")
    if status == "failed":
        summary["failure"] = failed_step(state) or {
            "step": state.get("current_step_id") or "", "error": state.get("error") or "",
        }
        summary["log_tail"] = last_launch_tail(stream_log(root, run_id))
    if status == "completed":
        summary["pushed"] = pushed(root, summary["branch"])
        summary["pr_url"] = meta.get("pr_url", "")
    return summary


def list_runs(root):
    runs = []
    if runs_dir(root).is_dir():
        for path in sorted(runs_dir(root).glob("*/state.json")):
            run_id = path.parent.name
            try:
                if (read_json(path, {}) or {}).get("workflow_id") == "orchestrate":
                    runs.append(run_summary(root, run_id))
            except HelperError as error:
                if load_meta_safe(root, run_id).get("tool"):
                    runs.append({"run_id": run_id, "status": "unreadable", "error": str(error), "spec": "",
                                 "branch": "", "updated_at": ""})
    runs.sort(key=lambda run: run.get("updated_at") or "", reverse=True)
    return [run for run in runs if run["status"] != "completed" or not run.get("pr_url")]


ACTIONS = {
    "feature": action_feature,
    "commit": action_commit,
    "signoff-checklists": action_signoff_checklists,
    "next-phase": action_next_phase,
    "open-tasks": action_open_tasks,
    "check-plan": action_check_plan,
    "verify": action_verify,
}


def main(argv):
    env = dict(os.environ)
    action = argv[1] if len(argv) > 1 else env.get("ORCH_ACTION", "")
    for item in argv[2:]:
        key, _, value = item.partition("=")
        env[key] = value
    if action not in ACTIONS:
        print(f"unknown action {action!r}; expected one of {', '.join(ACTIONS)}", file=sys.stderr)
        return 2
    root = Path(env.get("ORCH_ROOT") or os.getcwd()).resolve()
    try:
        emit(ACTIONS[action](root, env))
    except HelperError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
