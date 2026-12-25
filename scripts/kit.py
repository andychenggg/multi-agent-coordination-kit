#!/usr/bin/env python3
"""Install and maintain the multi-agent workflow in a project.

Run inside the project:
  kit.py init --preset author|solo --lang en|zh    new project, active at once
  kit.py adopt --preset author|solo --lang en|zh   existing project, starts the handover
  kit.py activate    finish the handover
  kit.py upgrade     refresh the rule files, keep config.toml
  kit.py check       validate config.toml and the installation
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("kit.py needs Python 3.11 or newer")

from check_config import LANGUAGES, check, print_diagnostics

VERSION = "0.3.0"
KIT = Path(__file__).resolve().parent.parent
BEGIN = "<!-- multi-agent-coordination-kit:begin"
END = "<!-- multi-agent-coordination-kit:end -->"
ADOPTION = "docs/ADOPTION.md"
# Owned by the kit: overwritten by upgrade. config.toml belongs to the project.
MANAGED = {
    "assets/COORDINATOR.md": ".coordination/COORDINATOR.md",
    "assets/WORKER.md": ".coordination/WORKER.md",
    "assets/build-lock.sh": ".coordination/build-lock.sh",
    "assets/coordination.gitignore": ".coordination/.gitignore",
    "scripts/check_config.py": ".coordination/check_config.py",
    "scripts/dispatch.py": ".coordination/dispatch.py",
    "scripts/pick_account.py": ".coordination/pick_account.py",
    "scripts/quota.py": ".coordination/quota.py",
    "scripts/usage.py": ".coordination/usage.py",
    "NOTICE": ".coordination/NOTICE",
}
INVENTORY_TITLES = {
    "en": ["Unmerged branches", "Extra worktrees", "Stashes", "Uncommitted files",
           "Existing rule files", "none"],
    "zh": ["未合并分支", "额外的 worktree", "Stash", "未提交的文件", "已有规则文件", "无"],
}
RULE_FILES = [
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md", ".claude",
    ".cursorrules", ".cursor/rules", ".windsurfrules", ".github/copilot-instructions.md",
]


def git(*args, check=True):
    run = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and run.returncode:
        sys.exit(f"git {' '.join(args)} failed: {run.stderr.strip()}")
    return run.stdout.strip() if run.returncode == 0 else ""


def project_root():
    root = git("rev-parse", "--show-toplevel", check=False)
    if not root:
        sys.exit("Not a git repository. The workflow needs git worktrees; run `git init` first.")
    if not git("rev-parse", "--verify", "HEAD", check=False):
        sys.exit("The repository has no commit yet. Worktrees need one; make a first commit.")
    os.chdir(root)
    if Path(git("rev-parse", "--git-dir")).resolve() != Path(
            git("rev-parse", "--git-common-dir")).resolve():
        sys.exit("This is a linked worktree. Run kit.py in the main checkout.")
    return Path(root)


def integration_branch():
    for name in ("main", "master"):
        if git("rev-parse", "--verify", f"refs/heads/{name}", check=False):
            return name
    return git("branch", "--show-current") or sys.exit("Check out the integration branch first.")


def read_config(root):
    path = root / ".coordination/config.toml"
    if not path.exists():
        sys.exit("No .coordination/config.toml here. Run init or adopt first.")
    try:
        source = path.read_bytes().decode("utf-8")
        return source, tomllib.loads(source)
    except (OSError, ValueError, RecursionError) as error:
        sys.exit(f".coordination/config.toml is not valid TOML: {error}")


def load_config(root):
    return read_config(root)[1]


def set_top_level(root, key, value):
    path = root / ".coordination/config.toml"
    text, count = re.subn(rf'(?m)^{key} = "[^"]*"', f'{key} = "{value}"',
                          path.read_text(encoding="utf-8"), count=1)
    if not count:
        sys.exit(f'Cannot find `{key} = "..."` in config.toml')
    path.write_text(text, encoding="utf-8")


def write_config(root, preset, language, state):
    path = root / ".coordination/config.toml"
    if path.exists():
        sys.exit("This project already has .coordination/config.toml. Use upgrade, check or activate.")
    text = (KIT / f"presets/{language}/{preset}.toml").read_text(encoding="utf-8")
    text = text.replace('integration_branch = "main"',
                        f'integration_branch = "{integration_branch()}"')
    text = text.replace("worktrees/PROJECT", f"worktrees/{root.name}")
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    set_top_level(root, "state", state)


def copy_managed(root):
    for source, target in MANAGED.items():
        shutil.copy(KIT / source, root / target)


def create_docs(root, config):
    """Create the tracker and handoff template unless the project has its own."""
    project = config["project"]
    for asset, target in ((f"{config['language']}/TRACKER.md", project["tracker"]),
                          ("HANDOFF.md", f"{project['handoffs']}/_TEMPLATE.md")):
        path = root / target
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(KIT / "assets" / asset, path)


def install_rules(root):
    """Put the workflow into the files every agent session loads."""
    block = (KIT / "assets/AGENTS.block.md").read_text(encoding="utf-8").strip()
    agents = root / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.exists() else ""
    if BEGIN in text:
        if END not in text:
            sys.exit("AGENTS.md has the kit's begin marker but no end marker. Fix it by hand.")
        start, end = text.index(BEGIN), text.index(END) + len(END)
        text = text[:start] + block + text[end:]
    else:
        text = f"{text.rstrip()}\n\n{block}\n" if text.strip() else f"{block}\n"
    agents.write_text(text, encoding="utf-8")

    claude = root / "CLAUDE.md"
    if not claude.exists():
        claude.write_text("@AGENTS.md\n", encoding="utf-8")
    elif not imports_agents(claude, agents):
        old = claude.read_text(encoding="utf-8").rstrip()
        claude.write_text(f"{old}\n\n@AGENTS.md\n", encoding="utf-8")


def imports_agents(claude, agents):
    return claude.samefile(agents) or bool(
        re.search(r"(?m)^\s*@(\./)?AGENTS\.md\b", claude.read_text(encoding="utf-8")))


def inventory(root, language):
    branch = integration_branch()
    *titles, none = INVENTORY_TITLES[language]

    def section(title, lines):
        return f"### {title}\n\n" + ("\n".join(f"- `{x}`" for x in lines) or none)

    unmerged = git("for-each-ref", f"--no-merged={branch}", "refs/heads",
                   "--format=%(refname:short)  %(objectname:short)  %(committerdate:short)")
    worktrees = git("worktree", "list").splitlines()[1:]
    found = [
        unmerged.splitlines(),
        worktrees,
        git("stash", "list").splitlines(),
        git("-c", "core.quotepath=off", "status", "--short").splitlines(),
        [f for f in RULE_FILES if (root / f).exists()],
    ]
    return "\n\n".join(section(*pair) for pair in zip(titles, found))


def installation_errors(root, config):
    zh = config["language"] == "zh"
    errors = [f"`{target}` 缺失，请运行 upgrade。" if zh else f"`{target}` is missing. Run upgrade."
              for target in MANAGED.values() if not (root / target).exists()]
    version = config["kit_version"]
    if version != VERSION:
        errors.append(f"`kit_version` 当前为 {version!r}，应为 {VERSION!r}。请运行 upgrade。" if zh
                      else f"`kit_version` is {version!r}, but expected {VERSION!r}. Run upgrade.")
    if config.get("state") == "active":
        agents, claude = root / "AGENTS.md", root / "CLAUDE.md"
        if not agents.exists() or BEGIN not in agents.read_text(encoding="utf-8"):
            errors.append("AGENTS.md 缺少协作流程区块，请运行 upgrade。" if zh
                          else "AGENTS.md needs the workflow block. Run upgrade.")
        elif not claude.exists() or not imports_agents(claude, agents):
            errors.append("CLAUDE.md 需要导入 AGENTS.md，请运行 upgrade。" if zh
                          else "CLAUDE.md needs to import AGENTS.md. Run upgrade.")
    return errors


def report(root):
    config = load_config(root)
    errors, warnings = check(config, root=root)
    errors = errors or installation_errors(root, config)
    print_diagnostics(config, errors, warnings)
    if errors:
        sys.exit(1)
    if config["language"] == "zh":
        print(f"检查通过。状态为 {config['state']}，共 {len(config['steps'])} 个步骤，"
              f"协调者模型为 {config['coordinator']['model']}。")
    else:
        print(f"ok: state {config['state']}, {len(config['steps'])} steps, "
              f"coordinator {config['coordinator']['model']}")


def cmd_init(root, args):
    write_config(root, args.preset, args.lang, "active")
    copy_managed(root)
    create_docs(root, load_config(root))
    install_rules(root)
    report(root)


def cmd_adopt(root, args):
    if (root / ADOPTION).exists():
        sys.exit(f"{ADOPTION} already exists. Finish that handover or move the file away.")
    found = inventory(root, args.lang)  # before the kit adds files of its own
    write_config(root, args.preset, args.lang, "adopting")
    copy_managed(root)
    create_docs(root, load_config(root))
    text = (KIT / f"assets/{args.lang}/ADOPTION.md").read_text(encoding="utf-8")
    text = text.replace("{{DATE}}", datetime.date.today().isoformat())
    text = text.replace("{{BRANCH}}", integration_branch()).replace("{{INVENTORY}}", found)
    (root / ADOPTION).write_text(text, encoding="utf-8")
    report(root)
    print(f"next: work through {ADOPTION}, then run activate")


def cmd_activate(root, args):
    config = load_config(root)
    if config.get("state") == "active":
        sys.exit("The workflow is already active.")
    checklist = root / ADOPTION
    if not checklist.exists():
        sys.exit(f"{ADOPTION} is missing, so the handover cannot be verified.")
    open_items = re.findall(r"(?m)^\s*- \[ \] (.+)$", checklist.read_text(encoding="utf-8"))
    problems = [f"open: {item}" for item in open_items]
    errors, warnings = check(config, root=root)
    problems += errors
    if problems:
        print_diagnostics(config, [], warnings)
        sys.exit("The handover is not finished:\n" + "\n".join(problems))
    install_rules(root)
    set_top_level(root, "state", "active")
    report(root)


def migrate_config(root, source, config):
    expected = {**config, "kit_version": VERSION}
    zh = config.get("language") == "zh"
    versioned = source
    if config.get("kit_version") != VERSION:
        pattern = r"""(?m)^([ \t]*(?:kit_version|"kit_version"|'kit_version')[ \t]*=[ \t]*)(["'])[^"'\r\n]*\2(?=[ \t]*(?:#|\r?$))"""
        versioned = re.sub(pattern, rf"\g<1>\g<2>{VERSION}\g<2>", source, count=1)
        if tomllib.loads(versioned).get("kit_version") != VERSION:
            sys.exit(f'请手动将 kit_version 改为 "{VERSION}" 后重试。' if zh
                     else f'Set kit_version to "{VERSION}" manually and retry.')
    weekly, task = "weekly_per_5h_window", "task_5h_percent"
    defaults = {weekly: 10, task: {"small": 15, "medium": 35, "large": 70}}
    accounts = config.get("accounts")
    pending = [key for key, value in defaults.items() if isinstance(accounts, dict) and accounts.get(key) == value]
    candidate, verified = versioned, False
    if pending:
        expected["accounts"] = {key: value for key, value in accounts.items() if key not in pending}
        table, lines = "", []
        for line in versioned.splitlines(keepends=True):
            content, marker, comment = line.partition("#")
            statement = content.strip()
            if statement.startswith("["):
                table = statement
            if ((weekly in pending and table == "[accounts]" and re.fullmatch(rf"{weekly}\s*=\s*10", statement))
                    or (task in pending and table == "[accounts.task_5h_percent]" and statement)):
                line = re.match(r"[ \t]*", line)[0] + marker + comment if marker else ""
            lines.append(line)
        candidate = "".join(lines)
        try:
            verified = tomllib.loads(candidate) == expected
        except (ValueError, RecursionError):
            pass
    result = candidate if verified else versioned
    if result != source:
        (root / ".coordination/config.toml").write_bytes(result.encode("utf-8"))
    for key in pending:
        if verified:
            print(f"已移除 accounts.{key}，改用自动学习。" if zh else f"Removed accounts.{key} to enable automatic learning.")
        else:
            print(f"请手动删除 accounts.{key} 以启用自动学习。" if zh else f"Remove accounts.{key} manually to enable automatic learning.")


def cmd_upgrade(root, args):
    source, config = read_config(root)
    copy_managed(root)
    if config.get("state") == "active":
        install_rules(root)
    migrate_config(root, source, config)
    report(root)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "adopt"):
        command = commands.add_parser(name)
        command.add_argument("--preset", choices=["author", "solo"], required=True)
        command.add_argument("--lang", choices=LANGUAGES, required=True)
    for name in ("activate", "upgrade", "check"):
        commands.add_parser(name)
    args = parser.parse_args()
    root = project_root()
    if args.command == "check":
        report(root)
    else:
        globals()[f"cmd_{args.command}"](root, args)


if __name__ == "__main__":
    main()
