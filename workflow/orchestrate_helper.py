import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

LOCK_STALE_SECONDS = 3600
PHASE_HEADING = re.compile(r"^##\s+(Phase\b.*|Convergence\b.*)$", re.IGNORECASE)
TASK_LINE = re.compile(r"^\s*-\s+\[( |x|X)\]\s+(.*)$")
VERIFY_BLOCK = re.compile(r"```verify\s*\n(.*?)```", re.DOTALL)
PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9_]+\]")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
PRIORITY = re.compile(r"\s*\(Priority:[^)]*\)", re.IGNORECASE)


class HelperError(Exception):
    pass


def emit(data):
    print(json.dumps(data))


def git(root, *args, check=True):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise HelperError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def feature_dir(root):
    pointer = root / ".specify" / "feature.json"
    if not pointer.is_file():
        raise HelperError(".specify/feature.json not found; run speckit.specify first")
    value = json.loads(pointer.read_text(encoding="utf-8")).get("feature_directory")
    if not value:
        raise HelperError(".specify/feature.json has no feature_directory")
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return path


def relative(root, path):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def exclude_run_state(root):
    exclude = Path(git(root, "rev-parse", "--git-path", "info/exclude"))
    if not exclude.is_absolute():
        exclude = root / exclude
    entry = ".specify/workflows/runs/"
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    if entry not in existing.splitlines():
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            if existing and not existing.endswith("\n"):
                handle.write("\n")
            handle.write(entry + "\n")


def action_feature(root, env):
    directory = feature_dir(root)
    branch = directory.name
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if current != branch:
        exists = git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
        if exists:
            git(root, "switch", branch)
        else:
            git(root, "switch", "-c", branch)
    (directory / "orchestrator").mkdir(parents=True, exist_ok=True)
    exclude_run_state(root)
    return {"dir": relative(root, directory), "branch": branch}


def action_constitution(root, env):
    path = root / ".specify" / "memory" / "constitution.md"
    if not path.is_file():
        return {"status": "missing"}
    text = HTML_COMMENT.sub("", path.read_text(encoding="utf-8"))
    if PLACEHOLDER.search(text):
        return {"status": "template"}
    return {"status": "ok"}


def action_commit(root, env):
    message = env.get("ORCH_MESSAGE", "").strip()
    if not message:
        raise HelperError("ORCH_MESSAGE is required")
    exclude_run_state(root)
    git(root, "add", "-A")
    staged = git(root, "diff", "--cached", "--name-only")
    if not staged:
        return {"committed": False}
    git(root, "commit", "-q", "-m", message)
    return {"committed": True, "sha": git(root, "rev-parse", "--short", "HEAD")}


def action_signoff_checklists(root, env):
    checklists = feature_dir(root) / "checklists"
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
    current = {"phase": "", "open": [], "done": 0}
    for line in text.splitlines():
        heading = PHASE_HEADING.match(line)
        if heading:
            if current["phase"] or current["open"] or current["done"]:
                phases.append(current)
            current = {"phase": heading.group(1).strip(), "open": [], "done": 0}
            continue
        task = TASK_LINE.match(line)
        if task:
            if task.group(1) == " ":
                current["open"].append(task.group(2).strip())
            else:
                current["done"] += 1
    if current["phase"] or current["open"] or current["done"]:
        phases.append(current)
    return phases


def tasks_file(root):
    path = feature_dir(root) / "tasks.md"
    if not path.is_file():
        raise HelperError(f"{relative(root, path)} not found; run speckit.tasks first")
    return path


def phase_title(phase):
    title = PRIORITY.sub("", phase)
    title = "".join(char for char in title if char.isascii() or char.isalnum())
    return " ".join(title.split())


def action_next_phase(root, env):
    phases = parse_tasks(tasks_file(root).read_text(encoding="utf-8"))
    for phase in phases:
        if phase["open"]:
            name = phase["phase"] or "Unphased tasks"
            return {"phase": name, "title": phase_title(name), "remaining": len(phase["open"])}
    return {"phase": "", "title": "", "remaining": 0}


def action_open_tasks(root, env):
    phases = parse_tasks(tasks_file(root).read_text(encoding="utf-8"))
    open_tasks = [task for phase in phases for task in phase["open"]]
    result = {"count": len(open_tasks), "tasks": open_tasks}
    if env.get("ORCH_FAIL") == "1" and open_tasks:
        emit(result)
        raise HelperError(f"{len(open_tasks)} task(s) still open after the review rounds")
    return result


def verify_commands(root):
    plan = feature_dir(root) / "plan.md"
    if not plan.is_file():
        raise HelperError(f"{relative(root, plan)} not found; run speckit.plan first")
    blocks = VERIFY_BLOCK.findall(plan.read_text(encoding="utf-8"))
    commands = []
    for block in blocks:
        for line in block.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                commands.append(line)
    return commands


def action_verify(root, env):
    commands = verify_commands(root)
    log_path = feature_dir(root) / "orchestrator" / "verify.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    failed = None
    if not commands:
        failed = "(no verify block in plan.md)"
        lines.append("plan.md has no ```verify block listing build and test commands.")
    for command in commands:
        result = subprocess.run(command, shell=True, cwd=root, capture_output=True, text=True)
        lines.append(f"$ {command}\n(exit {result.returncode})\n{result.stdout}{result.stderr}")
        if result.returncode != 0:
            failed = command
            break
    log_path.write_text("\n".join(lines), encoding="utf-8")
    result = {"ok": failed is None, "failed_command": failed or "", "log": relative(root, log_path)}
    if env.get("ORCH_FAIL") == "1" and failed is not None:
        emit(result)
        raise HelperError(f"verification still failing: {failed}")
    return result


def lock_path(root, run_id):
    if not run_id:
        raise HelperError("run id is required")
    return root / ".specify" / "workflows" / "runs" / run_id / "orchestrate.lock"


def action_lock(root, env):
    path = lock_path(root, env.get("ORCH_RUN_ID", ""))
    me = {"host": socket.gethostname(), "session": env.get("ORCH_SESSION", ""), "time": int(time.time())}
    if path.is_file() and env.get("ORCH_TAKEOVER") != "1":
        holder = json.loads(path.read_text(encoding="utf-8"))
        same = holder.get("host") == me["host"] and holder.get("session") == me["session"]
        if not same:
            age = me["time"] - int(holder.get("time", 0))
            return {"locked": False, "holder": holder, "age_seconds": age, "stale": age > LOCK_STALE_SECONDS}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(me), encoding="utf-8")
    return {"locked": True, "holder": me}


def action_unlock(root, env):
    path = lock_path(root, env.get("ORCH_RUN_ID", ""))
    if path.is_file():
        path.unlink()
    return {"unlocked": True}


ACTIONS = {
    "feature": action_feature,
    "constitution": action_constitution,
    "commit": action_commit,
    "signoff-checklists": action_signoff_checklists,
    "next-phase": action_next_phase,
    "open-tasks": action_open_tasks,
    "verify": action_verify,
    "lock": action_lock,
    "unlock": action_unlock,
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
