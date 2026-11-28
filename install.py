import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
SETTINGS = json.loads((HOME / "tools.json").read_text(encoding="utf-8"))
SKILL_TEMPLATE = (HOME / "skill" / "SKILL.md").read_text(encoding="utf-8")
LAUNCHER_TEMPLATE = (HOME / "bin" / "orchestrate.ps1").read_text(encoding="utf-8")


def skill_dir(tool):
    return Path(os.path.expanduser(tool["skills_dir"])) / "orchestrate"


def render(template):
    return template.replace("{{HOME}}", HOME.as_posix())


def launcher_path():
    result = subprocess.run(["uv", "tool", "dir", "--bin"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip()) / "orchestrate.ps1"


def install_launcher():
    target = launcher_path()
    if target is None:
        print(f"Could not find uv's tool bin folder; run the orchestrator with: uv run --no-project python \"{HOME / 'orchestrate.py'}\"")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(LAUNCHER_TEMPLATE), encoding="utf-8")
    print(f"Installed {target}; run orchestrate from PowerShell 7 (the folder is on PATH when uv tools work).")


def uninstall_launcher():
    target = launcher_path()
    if target and target.is_file() and "orchestrate.py" in target.read_text(encoding="utf-8"):
        target.unlink()
        print(f"Removed {target}")


def selected_tools(names, on_path):
    tools = SETTINGS["tools"]
    if names:
        unknown = [name for name in names if name not in tools]
        if unknown:
            raise SystemExit(f"unknown tool(s): {', '.join(unknown)}; known: {', '.join(tools)}")
        return {name: tools[name] for name in names}
    if not on_path:
        return dict(tools)
    return {name: tool for name, tool in tools.items() if shutil.which(tool["executable"])}


def speckit_version():
    if not shutil.which("specify"):
        return None
    result = subprocess.run(["specify", "version"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    match = re.search(r"\b(\d+\.\d+\.\d+)\b", result.stdout)
    return match.group(1) if match else "unknown"


def ensure_speckit(install):
    pinned = SETTINGS["speckit_version"]
    installed = speckit_version()
    command = ["uv", "tool", "install", "--force", f"specify-cli=={pinned}"]
    if installed == pinned:
        print(f"Spec Kit {pinned} is installed.")
        return
    if installed is None and install:
        print(f"Installing Spec Kit {pinned}: {' '.join(command)}")
        subprocess.run(command, check=True)
        return
    state = "not installed" if installed is None else f"{installed} installed"
    print(f"Spec Kit {pinned} is pinned but {state}. Install the pinned version with:\n  {' '.join(command)}")


def check_prerequisites():
    missing = [name for name in ("git", "pwsh") if not shutil.which(name)]
    if missing:
        print(f"Missing on PATH: {', '.join(missing)}. The orchestrator needs git and PowerShell 7 (pwsh).")
    has_az, has_gh = shutil.which("az"), shutil.which("gh")
    if not has_az and not has_gh:
        print("Neither the Azure CLI (az) nor the GitHub CLI (gh) is on PATH. Install az for Azure DevOps repositories and gh for GitHub repositories.")
    if has_az and "azure-devops" not in subprocess.run(
        ["az", "extension", "list", "--query", "[].name", "-o", "tsv"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout.split():
        print("The Azure CLI azure-devops extension is missing. Add it with:\n  az extension add --name azure-devops")


def install(tools):
    for tool in tools.values():
        target = skill_dir(tool)
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(render(SKILL_TEMPLATE), encoding="utf-8")
        note = "" if tool.get("verified") else " (not yet verified end to end)"
        print(f"{tool['name']}: installed {target / 'SKILL.md'}{note}; invoke with {tool['invoke']}")


def uninstall(tools):
    for tool in tools.values():
        target = skill_dir(tool)
        skill = target / "SKILL.md"
        if skill.is_file() and "# Orchestrate" in skill.read_text(encoding="utf-8"):
            skill.unlink()
            if not any(target.iterdir()):
                target.rmdir()
            print(f"{tool['name']}: removed {skill}")


def main():
    parser = argparse.ArgumentParser(description="Install the /orchestrate skill into Claude Code and GitHub Copilot CLI.")
    parser.add_argument("--tools", help="comma-separated tool ids from tools.json; default: every tool found on PATH")
    parser.add_argument("--uninstall", action="store_true", help="remove the skill from every tool instead")
    parser.add_argument("--no-speckit", action="store_true", help="do not install Spec Kit when it is missing")
    args = parser.parse_args()
    if platform.system() != "Windows":
        print("The orchestrator supports Windows only.")
        return 1
    names = [name.strip() for name in args.tools.split(",")] if args.tools else []
    tools = selected_tools(names, on_path=not args.uninstall)
    if args.uninstall:
        uninstall(tools)
        uninstall_launcher()
        return 0
    if not tools:
        print("Neither claude nor copilot found on PATH. Pass --tools to choose explicitly.")
        return 1
    check_prerequisites()
    ensure_speckit(not args.no_speckit)
    install(tools)
    install_launcher()
    return 0


if __name__ == "__main__":
    sys.exit(main())
