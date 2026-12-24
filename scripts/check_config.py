#!/usr/bin/env python3
"""Validate the config.toml next to this script."""
import math
import re
import sys
from difflib import get_close_matches
from pathlib import Path
from reprlib import repr as short_repr

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("check_config.py needs Python 3.11 or newer")

LANGUAGES = ("en", "zh")
MISSING = object()
MODEL_KEYS = ("agent", "model", "effort")
TASK_DEFAULTS = {"small": 15, "medium": 40, "large": 75}


def shown(value):
    if value is MISSING:
        return "missing", "缺失"
    try:
        text = short_repr(value)
    except Exception:
        text = f"<{type(value).__name__}>"
    return text, text


def finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def safe_name(value):
    return type(value) is str and re.fullmatch(r"[\w-](?:[\w.-]*[\w-])?", value)


class Diagnostics:
    def __init__(self, language):
        self.zh = type(language) is str and language == "zh"
        self.errors = []
        self.warnings = []

    def bad(self, field, value, en, zh):
        current_en, current_zh = shown(value)
        message = (f"`{field}` 当前为 {current_zh}，应{zh}。" if self.zh
                   else f"`{field}` is {current_en}. The expected setting is {en}.")
        if (field in ("accounts.weekly_per_5h_window", "accounts.task_5h_percent")
                or field.startswith("accounts.task_5h_percent.")):
            message += ("想让脚本自动学习，可以删掉这一项。" if self.zh
                        else " You can remove this setting to let the script learn automatically.")
        self.errors.append(message)

    def warn(self, en, zh):
        self.warnings.append(zh if self.zh else en)

    def known_fields(self, fields, path, keys):
        for key in fields:
            if type(key) is str and key in keys:
                continue
            name = key if type(key) is str else shown(key)[0]
            field = f"{path}.{name}" if path else name
            closest = get_close_matches(name, keys, n=1)
            en = f" Did you mean `{closest[0]}`?" if closest else ""
            zh = f" 你是否想写 `{closest[0]}`？" if closest else ""
            self.warn(f"`{field}` is an unrecognized key.{en}", f"`{field}` 是无法识别的键。{zh}")

    def table(self, field, value, keys):
        if type(value) is not dict:
            self.bad(field, value, "a table", "填写一个表")
            return {}
        self.known_fields(value, field, keys)
        return value

    def text(self, field, value):
        if type(value) is str and value.strip() and "\0" not in value:
            return value
        self.bad(field, value, "a nonempty string without NUL characters", "填写不含空字符的非空字符串")

    def choice(self, field, value, choices):
        if type(value) is str and value in choices:
            return value
        options = ", ".join(map(repr, choices))
        self.bad(field, value, f"one of {options}", f"从 {options} 中选择一项")

    def integer(self, field, value):
        if type(value) is int and value >= 1:
            return value
        self.bad(field, value, "an integer of at least 1", "填写大于或等于 1 的整数")

    def number(self, field, value, interval, in_range):
        if finite_number(value) and in_range(value):
            return value
        self.bad(field, value, f"a finite number in {interval}", f"填写范围为 {interval} 的有限数字")

    def model(self, path, spec, *, require_effort=False, has_agent=True):
        keys = MODEL_KEYS if has_agent else ("model", "effort")
        table = self.table(path, spec, keys)
        if type(spec) is not dict:
            return None
        agent = self.text(f"{path}.agent", table.get("agent", MISSING)) if has_agent else None
        model = self.text(f"{path}.model", table.get("model", MISSING))
        if require_effort or "effort" in table:
            self.text(f"{path}.effort", table.get("effort", MISSING))
        if agent and model:
            return agent, model


def check_project(config, diagnostics, root):
    keys = ("integration_branch", "tracker", "handoffs", "worktree_root")
    value = config.get("project", MISSING)
    project = diagnostics.table("project", value, keys)
    if type(value) is not dict:
        return
    for key in keys[:-1]:
        diagnostics.text(f"project.{key}", project.get(key, MISSING))
    worktree = diagnostics.text("project.worktree_root", project.get("worktree_root", MISSING))
    if worktree is None:
        return
    try:
        root = Path.cwd() if root is None else Path(root).resolve()
        location = (root / Path(worktree).expanduser()).resolve()
    except (OSError, RuntimeError, ValueError):
        diagnostics.bad("project.worktree_root", worktree, "a resolvable filesystem path",
                        "填写可解析的文件系统路径")
        return
    if location.is_relative_to(root):
        diagnostics.warn(f"`project.worktree_root` is {worktree!r}, inside the repository. "
                         "Use a directory outside the repository.",
                         f"`project.worktree_root` 当前为 {worktree!r}，位于仓库内。建议改用仓库外的目录。")


def check_coordinator(config, diagnostics):
    value = config.get("coordinator", MISSING)
    coordinator = diagnostics.table("coordinator", value, (*MODEL_KEYS, "fallback", "count"))
    if type(value) is not dict:
        return
    if "count" in coordinator:
        diagnostics.bad("coordinator.count", coordinator["count"],
                        "the key to be omitted because there is exactly one coordinator",
                        "省略此项，因为只有一个协调者")
    for key in ("agent", "model"):
        diagnostics.text(f"coordinator.{key}", coordinator.get(key, MISSING))
    if "effort" in coordinator:
        diagnostics.text("coordinator.effort", coordinator["effort"])
    if "fallback" in coordinator:
        diagnostics.model("coordinator.fallback", coordinator["fallback"])


def check_limits(config, diagnostics):
    required = ("max_parallel_workers", "max_fix_rounds", "max_models_per_step")
    keys = (*required, "max_task_fix_rounds", "max_task_quota_ratio")
    value = config.get("limits", MISSING)
    limits = diagnostics.table("limits", value, keys)
    if type(value) is not dict:
        return {}
    validated = {key: diagnostics.integer(f"limits.{key}", limits.get(key, MISSING))
                 for key in required}
    if "max_task_fix_rounds" in limits:
        diagnostics.integer("limits.max_task_fix_rounds", limits["max_task_fix_rounds"])
    if "max_task_quota_ratio" in limits:
        diagnostics.number("limits.max_task_quota_ratio", limits["max_task_quota_ratio"],
                           "[1, ∞)", lambda n: n >= 1)
    rounds = validated["max_fix_rounds"]
    if rounds is not None and rounds > 3:
        current = shown(rounds)[0]
        diagnostics.warn(f"`limits.max_fix_rounds` is {current}. Consider at most 3 rounds per model.",
                         f"`limits.max_fix_rounds` 当前为 {current}。建议每个模型最多尝试 3 轮。")
    return validated


def check_accounts(config, diagnostics, dispatcher):
    keys = ("strategy", "switch_margin", "weekly_per_5h_window", "use_system_account",
            "task_5h_percent", "ignore_5h", "wake_unused_at", "warmup")
    value = config.get("accounts", MISSING)
    accounts = diagnostics.table("accounts", value, keys)
    if type(value) is not dict:
        return
    strategy = diagnostics.choice("accounts.strategy", accounts.get("strategy", MISSING),
                                  ("weekly_urgency", "current"))
    if strategy == "weekly_urgency" and dispatcher == "manual":
        diagnostics.bad("accounts.strategy", strategy, "'current' with dispatcher = 'manual' "
                        "or dispatcher = 'orca' with 'weekly_urgency'",
                        "在 dispatcher = 'manual' 时改用 'current'，或将 dispatcher 改为 'orca'")
    if "use_system_account" in accounts:
        diagnostics.choice("accounts.use_system_account", accounts["use_system_account"],
                           ("last", "any", "never"))
    for key in ("switch_margin", "wake_unused_at"):
        if key in accounts:
            diagnostics.number(f"accounts.{key}", accounts[key], "[0, 1]", lambda n: 0 <= n <= 1)
    if "weekly_per_5h_window" in accounts:
        diagnostics.number("accounts.weekly_per_5h_window", accounts["weekly_per_5h_window"],
                           "(0, 100]", lambda n: 0 < n <= 100)
    if "ignore_5h" in accounts and type(accounts["ignore_5h"]) is not bool:
        diagnostics.bad("accounts.ignore_5h", accounts["ignore_5h"], "true or false", "填写 true 或 false")

    path = "accounts.task_5h_percent"
    percentages = diagnostics.table(path, accounts.get("task_5h_percent", {}), TASK_DEFAULTS)
    effective = {**TASK_DEFAULTS, **percentages}
    small, medium, large = (
        diagnostics.number(f"{path}.{size}", effective[size], "(0, 100]", lambda n: 0 < n <= 100)
        for size in TASK_DEFAULTS
    )
    if None not in (small, medium, large) and not small <= medium <= large:
        diagnostics.bad(path, {size: effective[size] for size in TASK_DEFAULTS},
                        "small ≤ medium ≤ large after applying defaults",
                        "在补齐起始值后满足 small ≤ medium ≤ large")

    warmup = accounts.get("warmup", {})
    if type(warmup) is not dict:
        diagnostics.bad("accounts.warmup", warmup, "a table of agent names and model settings",
                        "填写以 agent 名称为键、模型设置为值的表")
        return
    for agent, spec in warmup.items():
        if diagnostics.text("accounts.warmup agent name", agent):
            diagnostics.model(f"accounts.warmup.{agent}", spec, require_effort=True, has_agent=False)


def check_worker(step, path, name, diagnostics, limits, dispatcher):
    models = step.get("models", MISSING)
    if type(models) is not list:
        diagnostics.bad(f"{path}.models", models, "a nonempty list of model tables", "填写非空的模型表列表")
        models = []
    identities = [diagnostics.model(f"{path}.models[{index}]", spec)
                  for index, spec in enumerate(models)]
    count = diagnostics.integer(f"{path}.count", step.get("count", 1))
    if count is not None:
        if type(step.get("models")) is list and count > len(models):
            diagnostics.bad(f"{path}.count", count, f"at most the number of models ({len(models)})",
                            f"不超过模型数量（{len(models)}）")
        for key in ("max_parallel_workers", "max_models_per_step"):
            bound = limits.get(key)
            if bound is not None and count > bound:
                maximum = shown(bound)[0]
                diagnostics.bad(f"{path}.count", count, f"at most limits.{key} ({maximum})",
                                f"不超过 limits.{key}（{maximum}）")
        seen = set()
        for index, identity in enumerate(identities[:count]):
            if identity in seen:
                diagnostics.bad(f"{path}.models[{index}]", models[index],
                                "a different agent and model pair among the models started together",
                                "为同时启动的模型填写不同的 agent 和 model 组合")
            if identity is not None:
                seen.add(identity)
        if name == "implement" and count > 1:
            current = shown(count)[0]
            diagnostics.warn(f"`{path}.count` for implement is {current}. Consider one implementation worker.",
                             f"implement 的 `{path}.count` 当前为 {current}。建议只派一个实现 worker。")
    if len(models) == 1 and not (dispatcher == "manual" and limits.get("max_models_per_step") == 1):
        diagnostics.warn(f"`{path}.models` has one model. Consider adding a fallback.",
                         f"`{path}.models` 只有一个模型。建议添加后备模型。")
    if "small_task_model" in step:
        diagnostics.model(f"{path}.small_task_model", step["small_task_model"], require_effort=True)
    return identities[0] if identities else None


def check_steps(config, diagnostics, limits, dispatcher):
    steps = config.get("steps", MISSING)
    if type(steps) is not list or not steps:
        diagnostics.bad("steps", steps, "a nonempty list of step tables", "填写非空的步骤表列表")
        return
    ids = set()
    primary = {}
    keys = ("id", "does", "when", "run", "models", "count", "small_task_model")
    for index, value in enumerate(steps):
        path = f"steps[{index}]"
        step = diagnostics.table(path, value, keys)
        if type(value) is not dict:
            continue
        name = step.get("id", MISSING)
        if not safe_name(name):
            diagnostics.bad(f"{path}.id", name, "a filename using letters, digits, underscores, "
                            "hyphens or interior dots", "填写由字母、数字、下划线、连字符或中间的点组成的文件名")
            name = None
        elif name in ids:
            diagnostics.bad(f"{path}.id", name, "a unique step ID", "填写唯一的步骤 ID")
        else:
            ids.add(name)
        diagnostics.text(f"{path}.does", step.get("does", MISSING))
        diagnostics.choice(f"{path}.when", step.get("when", "always"), ("always", "ui", "risk"))
        run = diagnostics.choice(f"{path}.run", step.get("run", MISSING), ("coordinator", "worker"))
        if run == "coordinator":
            for key, allowed in (("models", []), ("count", 1)):
                if key in step and (type(step[key]) is not type(allowed) or step[key] != allowed):
                    diagnostics.bad(f"{path}.{key}", step[key], f"{allowed!r} or omission for a coordinator step",
                                    f"在协调者步骤中填写 {allowed!r} 或省略此项")
            if "small_task_model" in step:
                diagnostics.bad(f"{path}.small_task_model", step["small_task_model"],
                                "the key to be omitted for a coordinator step", "在协调者步骤中省略此项")
        elif run == "worker":
            if name == "integrate":
                diagnostics.bad(f"{path}.run", run, "'coordinator' for the integrate step",
                                "在 integrate 步骤中填写 'coordinator'")
            primary[name] = check_worker(step, path, name, diagnostics, limits, dispatcher)
    if primary.get("ui_design") and primary["ui_design"] == primary.get("ui_test"):
        agent, model = primary["ui_design"]
        diagnostics.warn(f"`ui_design` and `ui_test` both prefer {agent}/{model}. "
                         "Consider a different model for UI testing.",
                         f"`ui_design` 和 `ui_test` 都首选 {agent}/{model}。建议为界面测试换用其他模型。")


def check(config, *, root=None):
    """Return localized lists of errors and warnings for a parsed configuration."""
    if type(config) is not dict:
        diagnostics = Diagnostics("en")
        diagnostics.bad("config", config, "a TOML table", "填写 TOML 表")
        return diagnostics.errors, diagnostics.warnings
    language = config.get("language", MISSING)
    diagnostics = Diagnostics(language)
    diagnostics.known_fields(config, "", ("kit_version", "language", "state", "dispatcher", "project",
                                         "coordinator", "steps", "limits", "accounts"))
    diagnostics.text("kit_version", config.get("kit_version", MISSING))
    diagnostics.choice("language", language, LANGUAGES)
    diagnostics.choice("state", config.get("state", MISSING), ("adopting", "active"))
    dispatcher = diagnostics.choice("dispatcher", config.get("dispatcher", MISSING), ("orca", "manual"))
    check_project(config, diagnostics, root)
    check_coordinator(config, diagnostics)
    limits = check_limits(config, diagnostics)
    check_accounts(config, diagnostics, dispatcher)
    check_steps(config, diagnostics, limits, dispatcher)
    return diagnostics.errors, diagnostics.warnings


def print_diagnostics(config, errors, warnings):
    zh = Diagnostics(config.get("language")).zh
    for error in errors:
        print(("错误：" if zh else "error: ") + error)
    for warning in warnings:
        print(("提醒：" if zh else "warning: ") + warning)


def main():
    path = Path(__file__).resolve().with_name("config.toml")
    try:
        with path.open("rb") as file:
            config = tomllib.load(file)
    except (OSError, ValueError, RecursionError) as error:
        print(f"error: Could not read {path.name} as TOML: {error}")
        return 1
    errors, warnings = check(config, root=path.parent.parent)
    print_diagnostics(config, errors, warnings)
    if not errors:
        print("配置检查通过。" if config["language"] == "zh" else "ok: Config check passed.")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
