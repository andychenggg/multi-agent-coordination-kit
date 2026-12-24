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
    "scripts/pick_account.py": ".coordination/pick_account.py",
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


# Match complete strings and comments before looking for the punctuation that
# separates statements, keys and inline table entries. The source is already parsed.
TOML_TOKEN = re.compile(
    r'"""(?:\\[\s\S]|[^"\\]|"(?!\"\"))*"{3,5}'
    r"|'''[\s\S]*?'{3,5}"
    r'|"(?:\\.|[^"\\])*"'
    r"|'[^']*'"
    r"""|#[^\r\n]*|\r?\n|[{}\[\]=,.]|[^\s{}\[\]=,.#'"]+"""
)


def toml_statements(source):
    start, depth, tokens = 0, 0, []
    for token in TOML_TOKEN.finditer(source):
        value = token[0]
        if value.startswith("#"):
            continue
        if value.endswith("\n"):
            if depth == 0:
                if tokens:
                    yield start, token.end(), tokens
                start, tokens = token.end(), []
            continue
        depth += (value in ("[", "{")) - (value in ("]", "}"))
        tokens.append(token)
    if tokens:
        yield start, len(source), tokens


def toml_key(tokens):
    return tuple(next(iter(tomllib.loads(f"{token[0]} = 0"))) if token[0][0] in "\"'" else token[0]
                 for token in tokens[::2])


def toml_inline_entries(tokens):
    start, depth = 1, 0
    for index in range(1, len(tokens) - 1):
        value = tokens[index][0]
        if value == "," and depth == 0:
            yield tokens[start:index]
            start = index + 1
        depth += (value in ("[", "{")) - (value in ("]", "}"))
    if start < len(tokens) - 1:
        yield tokens[start:-1]


def assignment(tokens, table):
    equals = next(index for index, token in enumerate(tokens) if token[0] == "=")
    return table + toml_key(tokens[:equals]), tokens[equals + 1:]


def update_inline(tokens, table, target):
    """Yield deletion spans, including the separators for removed entries."""
    removed_start = last_kept_end = None
    for entry in toml_inline_entries(tokens):
        path, value = assignment(entry, table)
        if path[:len(target)] == target:
            if removed_start is None:
                removed_start = entry[0].start()
            continue
        if removed_start is not None:
            yield removed_start, entry[0].start(), ""
            removed_start = None
        last_kept_end = entry[-1].end()
        if target[:len(path)] == path and value[0][0] == "{":
            yield from update_inline(value, path, target)
    if removed_start is not None:
        start = last_kept_end if last_kept_end is not None else removed_start
        yield start, tokens[-2].end(), ""


def remove_statement(source, start, end, tokens):
    trailing = source[tokens[-1].end():end]
    comment = trailing.find("#")
    replacement = source[start:tokens[0].start()] + trailing[comment:] if comment >= 0 else ""
    return start, end, replacement


def config_edits(source, target, replacement=None):
    table = ()
    for start, end, tokens in toml_statements(source):
        if tokens[0][0] == "[":
            offset = 2 if tokens[1][0] == "[" else 1
            table = toml_key(tokens[offset:-offset])
            if replacement is None and table[:len(target)] == target:
                yield remove_statement(source, start, end, tokens)
            continue
        path, value = assignment(tokens, table)
        if replacement is not None:
            if path == target:
                yield value[0].start(), value[-1].end(), replacement
        elif path[:len(target)] == target:
            yield remove_statement(source, start, end, tokens)
        elif target[:len(path)] == path and value[0][0] == "{":
            yield from update_inline(value, path, target)


def update_config_source(source, target, replacement=None):
    edits = sorted(config_edits(source, target, replacement), reverse=True)
    for start, end, text in edits:
        source = source[:start] + text + source[end:]
    return source


def migrate_config(root, source, config):
    accounts = config.get("accounts")
    zh = config.get("language") == "zh"
    original = source
    notices = []
    if config.get("kit_version") != VERSION:
        source = update_config_source(source, ("kit_version",), f'"{VERSION}"')
    if isinstance(accounts, dict):
        if accounts.get("weekly_per_5h_window") == 10:
            source = update_config_source(source, ("accounts", "weekly_per_5h_window"))
            notices.append("已移除旧默认值 accounts.weekly_per_5h_window = 10，改用自动学习。" if zh
                           else "Removed the old accounts.weekly_per_5h_window default of 10 to enable "
                           "automatic learning.")
        if accounts.get("task_5h_percent") == {"small": 15, "medium": 35, "large": 70}:
            source = update_config_source(source, ("accounts", "task_5h_percent"))
            notices.append("已移除旧默认表 accounts.task_5h_percent（15/35/70），改用自动学习。" if zh
                           else "Removed the old accounts.task_5h_percent defaults of 15/35/70 to enable "
                           "automatic learning.")
    if source != original:
        (root / ".coordination/config.toml").write_bytes(source.encode("utf-8"))
        for notice in notices:
            print(notice)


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
