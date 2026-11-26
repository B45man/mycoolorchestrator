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
OS_KEY = "windows" if platform.system() == "Windows" else "linux"


def skill_dir(tool):
    return Path(os.path.expanduser(tool["skills_dir"][OS_KEY])) / "orchestrate"


def render(tool_id):
    return SKILL_TEMPLATE.replace("{{HOME}}", HOME.as_posix()).replace("{{TOOL}}", tool_id)


def selected_tools(names):
    tools = SETTINGS["tools"]
    if names:
        unknown = [name for name in names if name not in tools]
        if unknown:
            raise SystemExit(f"unknown tool(s): {', '.join(unknown)}; known: {', '.join(tools)}")
        return {name: tools[name] for name in names}
    return {name: tool for name, tool in tools.items() if shutil.which(tool["executable"])}


def speckit_version():
    if not shutil.which("specify"):
        return None
    result = subprocess.run(["specify", "version"], capture_output=True, text=True)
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


def install(tools):
    for tool_id, tool in tools.items():
        target = skill_dir(tool)
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(render(tool_id), encoding="utf-8")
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
    parser = argparse.ArgumentParser(description="Install the /orchestrate skill into the AI coding tools on this machine.")
    parser.add_argument("--tools", help="comma-separated tool ids from tools.json; default: every tool found on PATH")
    parser.add_argument("--uninstall", action="store_true", help="remove the skill instead")
    parser.add_argument("--no-speckit", action="store_true", help="do not install Spec Kit when it is missing")
    args = parser.parse_args()
    names = [name.strip() for name in args.tools.split(",")] if args.tools else []
    tools = selected_tools(names)
    if not tools:
        print("No supported tool found on PATH. Pass --tools to choose explicitly.")
        return 1
    if args.uninstall:
        uninstall(tools)
        return 0
    ensure_speckit(not args.no_speckit)
    install(tools)
    return 0


if __name__ == "__main__":
    sys.exit(main())
