"""Multi-provider hooks-file dialect registry for Claude Code and Claude Code (stdlib).

The single dialect seam (ADR-0022, ADR-0075): init.py, check_tamper.py, check_structure.py and
doctor.py call this registry instead of hard-coding a single provider format. All backward-
compatible module-level symbols (`DIALECT`, `HOOKS_REL`, `AGENT`, `load`, `kit_items`, ...)
delegate to the default `Claude CodeDialect` instance.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, cast

import config

SUPPORTED_PROVIDERS: tuple[str, ...] = ("claude",)
PROVIDER_CHOICES: tuple[str, ...] = ("claude", "all", "auto")
SEMANTIC_TIERS: tuple[str, ...] = ("fast", "balanced", "frontier")

# Claude Code constants (preserved at module level for backward compatibility).
DIALECT = "claude"
HOOKS_REL = ".claude/settings.json"
AGENT = "claude"
# Kit-owned groups of harness/templates/settings.claude.json, in template order.
TEMPLATE_GROUPS: tuple[str, ...] = (
    "harness-guards",
    "harness-post",
    "harness-session-start",
    "harness-stop",
)
# Retired kit-owned groups removed by ADR-0065 (v0.20.0); still recognized as kit-owned so
# `cli.py init --force` strips them cleanly on upgrade and `check_tamper` detects re-injection.
RETIRED_TEMPLATE_GROUPS: frozenset[str] = frozenset(
    {
        "harness-pre-invocation",
        "harness-post-invocation",
    }
)
RENDERED_EVENTS: dict[str, str] = {  # Claude Code hook event -> harness CLI event
    "PreToolUse": "pre",
    "PostToolUse": "post",
    "SessionStart": "session-start",
    "Stop": "stop",
}
# Claude Code hook events, from docs/agent-setup.md (checked 2026-12-23, ADR-0065).
# PreInvocation/PostInvocation are no-op in the kit but remain valid for third-party hooks.
KNOWN_EVENTS: frozenset[str] = frozenset(RENDERED_EVENTS) | frozenset(
    {"PreInvocation", "PostInvocation"}
)
TOOL_EVENTS: frozenset[str] = frozenset({"PreToolUse", "PostToolUse"})
QUOTES_RULE_APPLIES_TO_THIRD_PARTY = False  # ADR-0004: cmd.exe mangles quotes in every hook

PACK_PREFIX = "pack-"
_SOURCE_RUNTIME_RE = re.compile(r"(^|\s)(\.\./)?scripts/harness/")
_SOURCE_PACKS_RE = re.compile(r"(^|\s)(\.\./)?harness/packs/")
_DOTDIR_RUNTIME_RE = re.compile(r"(^|\s)(\.\./)?\.harness/runtime/")
_DOTDIR_PACKS_RE = re.compile(r"(^|\s)(\.\./)?\.harness/packs/")

_AG_TIER_MODELS: dict[str, str] = {
    "fast": "flash",
    "balanced": "Gemini Helium (High)",
    "frontier": "inherit",
}
_AG_SUBAGENT_MODELS: dict[str, str] = {
    "researcher": "flash",
    "planner": "inherit",
    "implementer": "Gemini Helium (High)",
    "code-reviewer": "inherit",
    "security-auditor": "inherit",
}
_AG_SUBAGENT_TOOLS: dict[str, tuple[str, ...]] = {
    "researcher": ("read_file",),
    "planner": ("read_file", "search_web"),
    "implementer": ("read_file", "edit_file", "write_file", "run_command", "manage_task"),
    "code-reviewer": ("read_file", "run_command", "manage_task"),
    "security-auditor": ("read_file", "run_command", "manage_task"),
}

# Claude Code constants (promoted from tools/claude_dialect.py, ADR-0033 / ADR-0075).
CLAUDE_HOOKS_REL = ".claude/settings.json"
CLAUDE_CLI = "scripts/harness/cli.py"
CLAUDE_DOTDIR_CLI = ".harness/runtime/cli.py"
CLAUDE_PROJECT_DIR = "${CLAUDE_PROJECT_DIR}"
CLAUDE_KIT_CLI_COMMAND = (
    'python "' + CLAUDE_PROJECT_DIR + "/" + CLAUDE_DOTDIR_CLI + '" hook <event> --agent claude'
)
CLAUDE_RENDERED_EVENTS: dict[str, str] = {
    "PreToolUse": "pre",
    "PostToolUse": "post",
    "SessionStart": "session-start",
    "Stop": "stop",
}
CLAUDE_KNOWN_EVENTS: frozenset[str] = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "PostToolUseFailure",
        "PermissionRequest",
        "PermissionDenied",
        "UserPromptSubmit",
        "UserPromptExpansion",
        "Notification",
        "Stop",
        "StopFailure",
        "SubagentStart",
        "SubagentStop",
        "SessionStart",
        "SessionEnd",
        "Setup",
        "PreCompact",
        "PostCompact",
        "InstructionsLoaded",
        "ConfigChange",
        "CwdChanged",
        "DirectoryAdded",
        "FileChanged",
        "WorktreeCreate",
        "WorktreeRemove",
        "TeammateIdle",
        "TaskCreated",
        "TaskCompleted",
        "PostToolBatch",
        "MessageDisplay",
        "PreModelSwitch",
        "PostModelSwitch",
        "Elicitation",
        "ElicitationResult",
    }
)
CLAUDE_HANDLER_TYPES: frozenset[str] = frozenset({"command", "http", "mcp_tool", "prompt", "agent"})
_CLAUDE_AGENT_FLAG_SCRIPTS: frozenset[str] = frozenset()
PACK_HOOK_COMMANDS: dict[str, tuple[str, ...]] = {
    "research-guard": (
        'python "'
        + CLAUDE_PROJECT_DIR
        + '/.harness/packs/research-guard/scripts/research_guard.py"',
    ),
    "terraform": (
        'python "' + CLAUDE_PROJECT_DIR + '/.harness/packs/terraform/scripts/terraform_guard.py"',
    ),
}
CLAUDE_KIT_COMMANDS: frozenset[str] = frozenset(
    {
        CLAUDE_KIT_CLI_COMMAND.replace("<event>", cli_event)
        for cli_event in CLAUDE_RENDERED_EVENTS.values()
    }
    | {command for pack in config.SUPPORTED_PACKS for command in PACK_HOOK_COMMANDS.get(pack, ())}
)
LEGACY_KIT_COMMANDS: frozenset[str] = frozenset(
    {
        *(
            f"python {CLAUDE_CLI} hook {cli_event} --agent claude"
            for cli_event in CLAUDE_RENDERED_EVENTS.values()
        ),
        *(
            f'python "{CLAUDE_PROJECT_DIR}/{CLAUDE_CLI}" hook {cli_event} --agent claude'
            for cli_event in CLAUDE_RENDERED_EVENTS.values()
        ),
        "python harness/packs/research-guard/scripts/research_guard.py",
        "python harness/packs/terraform/scripts/terraform_guard.py",
        (
            'python "'
            + CLAUDE_PROJECT_DIR
            + '/.harness/packs/research-guard/scripts/research_guard.py"'
        ),
    }
)

_CLAUDE_IMPORT_LINE = re.compile(r"^@(\S+)$")
_CLAUDE_DRIVE_LETTER = re.compile(r"^[A-Za-z]:")
_CLAUDE_SOURCE_RUNTIME_CLI_RE = re.compile(
    r'^(python3?\s+)(?:"\$\{CLAUDE_PROJECT_DIR\}/scripts/harness/cli\.py"|'
    r"(?:\.\./)?scripts/harness/cli\.py)(\s+.*)$"
)
_CLAUDE_DOTDIR_RUNTIME_CLI_RE = re.compile(
    r'^(python3?\s+)(?:"\$\{CLAUDE_PROJECT_DIR\}/\.harness/runtime/cli\.py"|'
    r"(?:\.\./)?\.harness/runtime/cli\.py)(\s+.*)$"
)
_CLAUDE_SOURCE_PACK_CMD_RE = re.compile(
    r'^(python3?\s+)(?:"\$\{CLAUDE_PROJECT_DIR\}/(?:\.harness/packs|harness/packs)/([^"\s]+)"|'
    r"(?:\.\./)?(?:\.harness/packs|harness/packs)/([^\s]+))(.*)$"
)
_CLAUDE_DOTDIR_PACK_CMD_RE = re.compile(
    r'^(python3?\s+)(?:"\$\{CLAUDE_PROJECT_DIR\}/\.harness/packs/([^"\s]+)"|'
    r"(?:\.\./)?\.harness/packs/([^\s]+))(.*)$"
)
_CLAUDE_TIER_MODELS: dict[str, str] = {
    "fast": "haiku",
    "balanced": "sonnet",
    "frontier": "inherit",
}
_CLAUDE_SUBAGENT_MODELS: dict[str, str] = {
    "researcher": "haiku",
    "planner": "inherit",
    "implementer": "sonnet",
    "code-reviewer": "inherit",
    "security-auditor": "inherit",
}
_CLAUDE_SUBAGENT_TOOLS: dict[str, tuple[str, ...]] = {
    "researcher": ("Read", "Grep", "Glob"),
    "planner": ("Read", "Grep", "Glob", "WebSearch", "WebFetch"),
    "implementer": ("Read", "Grep", "Glob", "Edit", "MultiEdit", "Write", "Bash"),
    "code-reviewer": ("Read", "Grep", "Glob", "Bash"),
    "security-auditor": ("Read", "Grep", "Glob", "Bash"),
}
_CLAUDE_REGISTRY_FRONTMATTER = '---\npaths:\n  - ".claude/rules/project/anti-patterns.md"\n---\n\n'
_CLAUDE_TOOL_MAP: tuple[tuple[str, str], ...] = (
    ("multi_replace_file_content", "MultiEdit"),
    ("replace_file_content", "Edit"),
    ("write_to_file", "Write"),
    ("write_file", "Write"),
    ("edit_file", "Edit"),
    ("read_file", "Read"),
    ("run_command", "Bash"),
    ("send_command_input", "Bash"),
    ("grep_search", "Grep"),
    ("find_by_name", "Glob"),
    ("read_url_content", "WebFetch"),
    ("search_web", "WebSearch"),
    ("manage_task", "checklist"),
)


@dataclass(frozen=True)
class HookEntry:
    event: str
    label: str
    raw: object
    owner: Literal["kit", "third"]
    matcher: str | None
    commands: tuple[str, ...]


class HooksFileError(Exception):
    """The hooks file is not a JSON object; the message never quotes the file content."""


class DialectAdapter(Protocol):
    """Provider dialect contract consumed by init, tamper, structure and doctor modules."""

    @property
    def name(self) -> str: ...
    @property
    def hooks_rel(self) -> str: ...
    @property
    def agent_dir(self) -> str: ...
    @property
    def guidance_file(self) -> str: ...
    @property
    def hooks_template(self) -> str: ...
    @property
    def quotes_rule_applies_to_third_party(self) -> bool: ...
    @property
    def rendered_events(self) -> Mapping[str, str]: ...
    @property
    def known_events(self) -> frozenset[str]: ...
    @property
    def tool_events(self) -> frozenset[str]: ...
    @property
    def tier_models(self) -> Mapping[str, str]: ...
    @property
    def subagent_models(self) -> Mapping[str, str]: ...
    @property
    def subagent_tools(self) -> Mapping[str, tuple[str, ...]]: ...

    def load(self, data: bytes) -> dict[str, object]: ...
    def kit_items(self, doc: dict[str, object]) -> list[dict[str, object]]: ...
    def strip_kit(self, doc: dict[str, object]) -> dict[str, object]: ...
    def insert_kit(
        self, stripped: dict[str, object], rendered: dict[str, object]
    ) -> dict[str, object]: ...
    def rewrite_command_for_layout(
        self, command: str, layout: config.Layout = config.SOURCE_LAYOUT
    ) -> str: ...
    def rewrite_doc_for_layout(
        self, doc: dict[str, object], layout: config.Layout = config.SOURCE_LAYOUT
    ) -> dict[str, object]: ...
    def add_pack_hooks(
        self,
        doc: dict[str, object],
        packs: Sequence[config.Pack],
        *,
        layout: config.Layout | None = None,
    ) -> None: ...
    def dump(self, doc: dict[str, object]) -> bytes: ...
    def walk(self, doc: dict[str, object]) -> tuple[list[HookEntry], list[str]]: ...
    def top_level_errors(self, doc: dict[str, object]) -> list[str]: ...
    def third_party_errors(self, entry: HookEntry) -> list[str]: ...
    def guidance_set(self, path: Path, root: Path) -> tuple[list[Path], list[str]]: ...
    def transform_rule(self, text: str, rel_dest: str) -> str: ...
    def transform_agent(self, name: str, text: str) -> str: ...
    def transform_skill_markdown(self, text: str, rel_dest: str) -> str: ...


def _make_unique_keys_hook(hooks_rel: str):
    """Build a JSON object_pairs_hook that rejects repeated keys at any depth."""

    def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        obj: dict[str, object] = {}
        for key, value in pairs:
            if key in obj:
                raise HooksFileError(f"{hooks_rel}: duplicate key `{key}`")
            obj[key] = value
        return obj

    return _unique_keys


def _load_json_object(data: bytes, hooks_rel: str, shape_msg: str) -> dict[str, object]:
    try:
        loaded: object = json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook=_make_unique_keys_hook(hooks_rel),
        )
    except UnicodeDecodeError as exc:
        raise HooksFileError(f"{hooks_rel}: not valid JSON (not UTF-8 text)") from exc
    except json.JSONDecodeError as exc:
        raise HooksFileError(f"{hooks_rel}: not valid JSON ({exc.msg}, line {exc.lineno})") from exc
    except RecursionError as exc:
        raise HooksFileError(f"{hooks_rel}: not valid JSON (nesting too deep)") from exc
    if not isinstance(loaded, dict):
        raise HooksFileError(shape_msg)
    return cast(dict[str, object], loaded)


def _as_map(value: object) -> dict[str, object] | None:
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _hooks_map(doc: dict[str, object]) -> dict[str, object]:
    hooks = doc.get("hooks")
    return cast(dict[str, object], hooks) if isinstance(hooks, dict) else {}


def _is_claude_kit_handler(handler: object) -> bool:
    handler_map = _as_map(handler)
    command = handler_map.get("command") if handler_map is not None else None
    # Trim ASCII spaces only: str.strip() drops NBSP/VT/US which shells do not split on.
    return (
        isinstance(command, str) and command.strip(" ") in CLAUDE_KIT_COMMANDS | LEGACY_KIT_COMMANDS
    )


def _claude_kit_handlers(doc: dict[str, object]) -> Iterator[tuple[str, object, object]]:
    for event, groups in _hooks_map(doc).items():
        if not isinstance(groups, list):
            continue
        for group in cast(list[object], groups):
            if not isinstance(group, dict):
                continue
            group_map = cast(dict[str, object], group)
            handlers = group_map.get("hooks")
            if not isinstance(handlers, list):
                continue
            for handler in cast(list[object], handlers):
                if _is_claude_kit_handler(handler):
                    yield event, group_map.get("matcher"), handler


def _claude_strip_groups(groups: list[object]) -> tuple[list[object], bool]:
    kept: list[object] = []
    had_kit = False
    for group in groups:
        group_map = _as_map(group)
        handlers = group_map.get("hooks") if group_map is not None else None
        if group_map is None or not isinstance(handlers, list):
            kept.append(group)
            continue
        others = [h for h in cast(list[object], handlers) if not _is_claude_kit_handler(h)]
        if len(others) == len(cast(list[object], handlers)):
            kept.append(group)
            continue
        had_kit = True
        if others:
            kept.append({**group_map, "hooks": others})
    return kept, had_kit


def _claude_rewrite_value(value: object, layout: config.Layout, adapter: ClaudeDialect) -> object:
    if isinstance(value, dict):
        raw_map = cast(dict[str, object], value)
        if _is_claude_kit_handler(raw_map):
            cmd = raw_map.get("command")
            if isinstance(cmd, str):
                return {**raw_map, "command": adapter.rewrite_command_for_layout(cmd, layout)}
        return {key: _claude_rewrite_value(item, layout, adapter) for key, item in raw_map.items()}
    if isinstance(value, list):
        return [_claude_rewrite_value(item, layout, adapter) for item in cast(list[object], value)]
    return value


def _claude_walk_groups(
    event: str, groups: list[object], label: str
) -> tuple[list[HookEntry], list[str]]:
    entries: list[HookEntry] = []
    errors: list[str] = []
    for index, group in enumerate(groups):
        group_label = f"{label}[{index}]"
        if not isinstance(group, dict):
            errors.append(f"{group_label}: must be an object")
            continue
        group_map = cast(dict[str, object], group)
        handlers = group_map.get("hooks")
        if not isinstance(handlers, list):
            errors.append(f"{group_label}: must have a `hooks` list of handlers")
            continue
        matcher = group_map.get("matcher")
        for position, raw in enumerate(cast(list[object], handlers)):
            entry_label = f"{group_label}.hooks[{position}]"
            handler = _as_map(raw)
            if handler is None:
                errors.append(f"{entry_label}: must be an object")
                continue
            command = handler.get("command")
            entries.append(
                HookEntry(
                    event=event,
                    label=entry_label,
                    raw=handler,
                    owner="kit" if _is_claude_kit_handler(handler) else "third",
                    matcher=matcher if isinstance(matcher, str) else None,
                    commands=(command,) if isinstance(command, str) else (),
                )
            )
    return entries, errors


def _is_link(path: Path) -> bool:
    return path.is_symlink()


def _real_path(path: Path) -> Path:
    """Resolve symlinks and NTFS junctions (`is_symlink()` misses junctions)."""
    return path.resolve()


def _claude_import_lines(text: str) -> list[str]:
    imports: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        marker = stripped[:3]
        if fence is None and marker in ("```", "~~~"):
            fence = marker
        elif fence is not None:
            if stripped.startswith(fence):
                fence = None
        elif match := _CLAUDE_IMPORT_LINE.match(stripped):
            imports.append(match.group(1))
    return imports


def _claude_resolve_import(raw: str, base: Path, root: Path) -> tuple[Path | None, str | None]:
    if raw.startswith(("/", "\\", "~")) or _CLAUDE_DRIVE_LETTER.match(raw) or os.path.isabs(raw):
        return None, "escapes the repository root"
    root_path = Path(os.path.normpath(root))
    target = Path(os.path.normpath(base / raw))
    if not target.is_relative_to(root_path):
        return None, "escapes the repository root"
    prefix = root_path
    for part in target.relative_to(root_path).parts:
        prefix = prefix / part
        if _is_link(prefix):
            return None, "is a symbolic link"
    if not _real_path(target).is_relative_to(_real_path(root_path)):
        return None, "escapes the repository root"
    if not target.is_file():
        return None, "does not exist"
    return target, None


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fields: dict[str, str] = {}
    current_key = ""
    for raw in lines[1:end]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line and not raw.startswith((" ", "\t", "-")):
            key, _, val = line.partition(":")
            current_key = key.strip()
            fields[current_key] = val.strip().strip('"').strip("'")
        elif current_key and (raw.startswith((" ", "\t")) or raw.strip().startswith("-")):
            fields[current_key] = (fields[current_key] + " " + line).strip()
    return fields, "\n".join(lines[end + 1 :])


def _yaml_double_quoted(value: str) -> str:
    stripped = value.strip()
    if len(stripped) >= 2 and (
        (stripped[0] == '"' and stripped[-1] == '"') or (stripped[0] == "'" and stripped[-1] == "'")
    ):
        stripped = stripped[1:-1]
    unescaped = stripped.replace('\\"', '"').replace("\\\\", "\\")
    escaped = unescaped.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


_CLAUDE_CORE_RULES: tuple[str, ...] = (
    "security.md",
    "ai-security.md",
    "behavior.md",
    "testing.md",
)
_CLAUDE_PROJECT_RULES: tuple[str, ...] = (
    "anti-patterns.md",
    "product.md",
    "structure.md",
    "tech.md",
)


def _adapt_claude_paths(text: str) -> str:
    for name in _CLAUDE_CORE_RULES:
        text = text.replace(f".agents/rules/{name}", f".claude/rules/core/{name}")
    for name in _CLAUDE_PROJECT_RULES:
        text = text.replace(f".agents/rules/{name}", f".claude/rules/project/{name}")
    text = text.replace(".agents" + "/hooks.json", ".claude/settings.json")
    text = text.replace(".agents" + "/rules/", ".claude/rules/")
    text = text.replace(".agents" + "/skills/", ".claude/skills/")
    text = text.replace(".agents" + "/agents/", ".claude/agents/")
    text = text.replace(".agents" + "/", ".claude/")
    return text


def _adapt_claude_tools(text: str) -> str:
    text = re.sub(
        r"- `manage_task`[^\n]*",
        "- Checklist estruturado na resposta para registrar o andamento.",
        text,
    )
    for old_tool, new_tool in _CLAUDE_TOOL_MAP:
        text = re.sub(rf"\b{old_tool}\b", new_tool, text)
    text = text.replace("`Bash` e `Bash`", "`Bash`")
    return text


class ClaudeDialect:
    """Claude Code dialect for `.claude/settings.json` (`{\"hooks\": {Event: [...]}}`)."""

    @property
    def name(self) -> str:
        return "claude"

    @property
    def hooks_rel(self) -> str:
        return CLAUDE_HOOKS_REL

    @property
    def agent_dir(self) -> str:
        return ".claude"

    @property
    def guidance_file(self) -> str:
        return "CLAUDE.md"

    @property
    def hooks_template(self) -> str:
        return "settings.claude.json"

    @property
    def quotes_rule_applies_to_third_party(self) -> bool:
        return False

    @property
    def rendered_events(self) -> Mapping[str, str]:
        return CLAUDE_RENDERED_EVENTS

    @property
    def known_events(self) -> frozenset[str]:
        return CLAUDE_KNOWN_EVENTS

    @property
    def tool_events(self) -> frozenset[str]:
        return TOOL_EVENTS

    @property
    def handler_types(self) -> frozenset[str]:
        return CLAUDE_HANDLER_TYPES

    @property
    def pack_hook_commands(self) -> Mapping[str, tuple[str, ...]]:
        return PACK_HOOK_COMMANDS

    @property
    def kit_commands(self) -> frozenset[str]:
        return CLAUDE_KIT_COMMANDS

    @property
    def legacy_kit_commands(self) -> frozenset[str]:
        return LEGACY_KIT_COMMANDS

    @property
    def tier_models(self) -> Mapping[str, str]:
        return _CLAUDE_TIER_MODELS

    @property
    def subagent_models(self) -> Mapping[str, str]:
        return _CLAUDE_SUBAGENT_MODELS

    @property
    def subagent_tools(self) -> Mapping[str, tuple[str, ...]]:
        return _CLAUDE_SUBAGENT_TOOLS

    def load(self, data: bytes) -> dict[str, object]:
        doc = _load_json_object(
            data,
            self.hooks_rel,
            f'{self.hooks_rel}: top level must be a settings object {{"hooks": {{Event: [...]}}}}',
        )
        if "hooks" in doc and not isinstance(doc["hooks"], dict):
            raise HooksFileError(
                f'{self.hooks_rel}: "hooks" must be an object {{Event: [matcher groups]}}'
            )
        return doc

    def kit_items(self, doc: dict[str, object]) -> list[dict[str, object]]:
        """One `{"event", "matcher", "handler"}` item per kit handler."""
        return [
            {"event": event, "matcher": matcher, "handler": handler}
            for event, matcher, handler in _claude_kit_handlers(doc)
        ]

    def strip_kit(self, doc: dict[str, object]) -> dict[str, object]:
        """Copy of `doc` without kit handlers, preserving top-level key order."""
        stripped = dict(doc)
        if not isinstance(doc.get("hooks"), dict):
            return stripped
        hooks: dict[str, object] = {}
        for event, groups in _hooks_map(doc).items():
            if not isinstance(groups, list):
                hooks[event] = groups
                continue
            kept, had_kit = _claude_strip_groups(cast(list[object], groups))
            if kept or not had_kit:
                hooks[event] = kept
        stripped["hooks"] = hooks
        return stripped

    def insert_kit(
        self, stripped: dict[str, object], rendered: dict[str, object]
    ) -> dict[str, object]:
        """Insert kit handlers of `rendered` into `stripped`, keeping third-party keys."""
        bundles: dict[tuple[str, str], tuple[object, list[object]]] = {}
        for event, matcher, handler in _claude_kit_handlers(rendered):
            key = (event, json.dumps(matcher))
            bundles.setdefault(key, (matcher, []))[1].append(handler)
        merged = dict(stripped)
        current = merged.get("hooks", {})
        if not isinstance(current, dict):
            raise HooksFileError(
                f'{self.hooks_rel}: "hooks" must be an object {{Event: [matcher groups]}}'
            )
        hooks = dict(cast(dict[str, object], current))
        for (event, _), (matcher, handlers) in bundles.items():
            raw_groups = hooks.get(event, [])
            if not isinstance(raw_groups, list):
                raise HooksFileError(
                    f"{self.hooks_rel} hooks.{event}: must be a list of matcher groups"
                )
            groups = list(cast(list[object], raw_groups))
            for index, group in enumerate(groups):
                if not isinstance(group, dict):
                    continue
                group_map = cast(dict[str, object], group)
                current_handlers = group_map.get("hooks")
                if group_map.get("matcher") == matcher and isinstance(current_handlers, list):
                    groups[index] = {
                        **group_map,
                        "hooks": [*handlers, *cast(list[object], current_handlers)],
                    }
                    break
            else:
                new_group: dict[str, object] = {} if matcher is None else {"matcher": matcher}
                new_group["hooks"] = list(handlers)
                groups.append(new_group)
            hooks[event] = groups
        merged["hooks"] = hooks
        return merged

    def rewrite_command_for_layout(
        self, command: str, layout: config.Layout = config.SOURCE_LAYOUT
    ) -> str:
        """Rewrite kit runtime and pack paths in `command` to match `layout`."""
        runtime_cli = f"{layout.runtime_rel.as_posix()}/cli.py"
        packs_prefix = layout.packs_rel.as_posix()
        if layout.name == "dotdir":
            match = _CLAUDE_SOURCE_RUNTIME_CLI_RE.match(command)
            if match is not None:
                return f'{match.group(1)}"{CLAUDE_PROJECT_DIR}/{runtime_cli}"{match.group(2)}'
            pack_match = _CLAUDE_SOURCE_PACK_CMD_RE.match(command)
            if pack_match is not None:
                pack_sub = pack_match.group(2) or pack_match.group(3)
                prefix, suffix = pack_match.group(1), pack_match.group(4)
                return f'{prefix}"{CLAUDE_PROJECT_DIR}/{packs_prefix}/{pack_sub}"{suffix}'
            return command
        match = _CLAUDE_DOTDIR_RUNTIME_CLI_RE.match(command)
        if match is not None:
            return f'{match.group(1)}"{CLAUDE_PROJECT_DIR}/{runtime_cli}"{match.group(2)}'
        pack_match = _CLAUDE_DOTDIR_PACK_CMD_RE.match(command)
        if pack_match is not None:
            pack_sub = pack_match.group(2) or pack_match.group(3)
            return f"{pack_match.group(1)}{packs_prefix}/{pack_sub}{pack_match.group(4)}"
        return command

    def rewrite_doc_for_layout(
        self, doc: dict[str, object], layout: config.Layout = config.SOURCE_LAYOUT
    ) -> dict[str, object]:
        """Return a copy of `doc` with kit-owned handler commands rewritten for `layout`."""
        rewritten = dict(doc)
        hooks = doc.get("hooks")
        if isinstance(hooks, dict):
            rewritten["hooks"] = _claude_rewrite_value(cast(object, hooks), layout, self)
        return rewritten

    def add_pack_hooks(
        self,
        doc: dict[str, object],
        packs: Sequence[config.Pack],
        *,
        layout: config.Layout | None = None,
    ) -> None:
        """Register pack hooks under `hooks.<Event>`, adding `--agent claude` where needed."""
        raw_hooks = doc.setdefault("hooks", {})
        if not isinstance(raw_hooks, dict):
            raise HooksFileError('"hooks" must be an object')
        hooks = cast(dict[str, object], raw_hooks)
        for pack in packs:
            for hook in pack.hooks:
                raw_groups = hooks.setdefault(hook.event, [])
                if not isinstance(raw_groups, list):
                    raise HooksFileError(f"event `{hook.event}` must be a list of matcher groups")
                groups = cast(list[object], raw_groups)
                command = (
                    hook.command
                    if layout is None
                    else self.rewrite_command_for_layout(hook.command, layout)
                )
                if "--agent " not in command and any(
                    f"/{script}" in command for script in _CLAUDE_AGENT_FLAG_SCRIPTS
                ):
                    command = f"{command} --agent claude"
                handler: dict[str, object] = {
                    "type": "command",
                    "command": command,
                    "timeout": hook.timeout,
                }
                target: dict[str, object] | None = None
                if hook.event in self.tool_events:
                    for group in groups:
                        group_map = (
                            cast(dict[str, object], group) if isinstance(group, dict) else {}
                        )
                        if group_map.get("matcher", "") == hook.matcher and isinstance(
                            group_map.get("hooks"), list
                        ):
                            target = group_map
                            break
                if target is not None:
                    cast(list[object], target["hooks"]).append(handler)
                elif hook.event in self.tool_events or hook.matcher:
                    groups.append({"matcher": hook.matcher, "hooks": [handler]})
                else:
                    groups.append({"hooks": [handler]})

    def dump(self, doc: dict[str, object]) -> bytes:
        return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    def walk(self, doc: dict[str, object]) -> tuple[list[HookEntry], list[str]]:
        """Every handler under `hooks.<Event>[i].hooks[j]`."""
        entries: list[HookEntry] = []
        errors: list[str] = []
        for event, groups in _hooks_map(doc).items():
            label = f"{self.hooks_rel} hooks.{event}"
            if event not in self.known_events:
                errors.append(
                    f"{label}: unknown Claude Code hook event (expected a documented event such as "
                    f"{', '.join(self.rendered_events)})"
                )
                continue
            if not isinstance(groups, list):
                errors.append(f"{label}: must be a list of matcher groups")
                continue
            found, problems = _claude_walk_groups(event, cast(list[object], groups), label)
            entries += found
            errors += problems
        return entries, errors

    def top_level_errors(self, doc: dict[str, object]) -> list[str]:
        errors: list[str] = []
        if "hooks" not in doc:
            errors.append(
                f'{self.hooks_rel}: missing "hooks" object '
                f"(project it with `python {CLAUDE_CLI} init --agent claude`)"
            )
        elif not isinstance(doc["hooks"], dict):
            errors.append(
                f'{self.hooks_rel}: "hooks" must be an object {{Event: [matcher groups]}}'
            )
        if doc.get("disableAllHooks") is True:
            errors.append(
                f"{self.hooks_rel}: disableAllHooks is true, which turns off every harness hook; "
                "remove it or set it to false"
            )
        return errors

    def third_party_errors(self, entry: HookEntry) -> list[str]:
        handler = _as_map(entry.raw) or {}
        kind = handler.get("type")
        if not isinstance(kind, str) or kind not in CLAUDE_HANDLER_TYPES:
            return [
                f"{entry.label}: `type` must be one of {', '.join(sorted(CLAUDE_HANDLER_TYPES))}"
            ]
        if kind == "command" and not any(command.strip() for command in entry.commands):
            return [f"{entry.label}: declares no `command`"]
        return []

    def guidance_set(self, path: Path, root: Path) -> tuple[list[Path], list[str]]:
        """Guidance file plus valid `@<path>` imports (one level; safe against traversal/links)."""
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return [path], []
        try:
            where = path.relative_to(root).as_posix()
        except ValueError:
            where = path.name
        paths = [path]
        errors: list[str] = []
        for raw in _claude_import_lines(text):
            target, reason = _claude_resolve_import(raw, path.parent, root)
            if target is None:
                errors.append(f"{where}: import `{raw}` {reason}")
            elif target not in paths:
                paths.append(target)
        return paths, errors

    def transform_rule(self, text: str, rel_dest: str) -> str:
        """Convert Claude Code rule frontmatter to Claude Code `paths:` format or plain markdown."""
        adapted = _adapt_claude_tools(_adapt_claude_paths(text))
        parsed = _parse_frontmatter(adapted)
        if parsed is None:
            return adapted.strip() + "\n"
        fields, body = parsed
        normalized_dest = rel_dest.replace("\\", "/")
        if normalized_dest.endswith("anti-patterns.md"):
            return _CLAUDE_REGISTRY_FRONTMATTER + body.lstrip().strip() + "\n"
        if "paths" in fields:
            return adapted.strip() + "\n"
        globs_val = fields.get("globs", "")
        trigger_val = fields.get("trigger", "")
        if trigger_val == "glob" or globs_val:
            raw_parts = [g.strip().strip('"').strip("'") for g in globs_val.split(",")]
            if not globs_val.strip() or any(not p for p in raw_parts):
                raise ValueError(
                    f"Rule `{rel_dest}` has empty or malformed `globs` for Claude `paths:`"
                )
            yaml_lines = ["---", "paths:"]
            yaml_lines.extend(f"  - {_yaml_double_quoted(g)}" for g in raw_parts)
            yaml_lines.append("---")
            return "\n".join(yaml_lines) + "\n\n" + body.lstrip().strip() + "\n"
        return body.lstrip().strip() + "\n"

    def transform_agent(self, name: str, text: str) -> str:
        """Convert subagent frontmatter and body to Claude Code format."""
        if name not in self.subagent_models or name not in self.subagent_tools:
            raise ValueError(f"Unknown subagent `{name}`")
        parsed = _parse_frontmatter(text)
        if parsed is None:
            raise ValueError(f"Subagent `{name}` is missing frontmatter")
        fields, body = parsed
        desc_yaml = _yaml_double_quoted(_adapt_claude_paths(fields.get("description", "")))
        model = self.subagent_models[name]
        tools = ", ".join(self.subagent_tools[name])
        if name == "implementer":
            for variant in ("High", "Medium", "Low"):
                body = body.replace(f'Model="Gemini Helium ({variant})"', "model: sonnet")
                body = body.replace(f"Gemini Helium ({variant})", "sonnet")
            body = body.replace('Model="flash"', "model: sonnet")
            body = body.replace("`flash`", "`sonnet`")
        body = body.replace("`flash` / `flash_lite`", "`haiku`")
        body = body.replace('`Model="flash"` ou `"flash_lite"`', "`model: haiku`")
        body = body.replace("`flash_lite`", "`haiku`")
        body = body.replace('"flash_lite"', '"haiku"')
        body = body.replace("`flash`", "`haiku`")
        body = body.replace('"flash"', '"haiku"')
        body = body.replace("`inherit` (`pro`)", "`inherit`")
        body = body.replace("`inherit` / `pro`", "`inherit`")
        body = _adapt_claude_tools(_adapt_claude_paths(body))
        body = re.sub(r"(?i)## Entrega via `?send_message`?", "## Entrega Final", body)
        body = body.replace(
            'Nunca passe `"parent"` nem invente UUID em `Recipient`: use `send_message` apenas se '
            "tiver o `conversationId` UUID exato do coordenador (caso o runtime já entregue "
            "automaticamente ao pai, devolva o relatório completo na saída final do turno).",
            "Devolva o relatório completo diretamente na saída final do turno.",
        )
        body = body.replace(
            "O relatório final vai ao coordenador via `send_message` (quando aplicável) "
            "ou na saída final do turno.",
            "O relatório final vai diretamente ao coordenador na saída final do turno.",
        )
        body = body.replace("no retorno via `send_message`", "no retorno ao coordenador")
        body = body.replace("no `send_message`,", "na resposta final,")
        body = re.sub(r"(?i)via `?send_message`?", "diretamente ao coordenador", body)
        body = re.sub(r"(?i)pela ferramenta `?send_message`?", "diretamente ao chamador", body)
        body = re.sub(r"(?i)com a ferramenta `?send_message`?", "diretamente", body)
        body = re.sub(r"(?i)ferramenta `?send_message`?", "resposta estruturada direta", body)
        body = body.replace("send_message", "saída direta")
        frontmatter = "\n".join(
            [
                "---",
                f"name: {name}",
                f"description: {desc_yaml}",
                f"model: {model}",
                f"tools: {tools}",
                "---",
            ]
        )
        return frontmatter + "\n\n" + body.lstrip().strip() + "\n"

    def transform_skill_markdown(self, text: str, rel_dest: str) -> str:
        """Adapt `.agents/` references to `.claude/` when projecting skills or `AGENTS.md`."""
        normalized_dest = rel_dest.replace("\\", "/")
        if normalized_dest == "AGENTS.md":
            text = text.replace(
                " (ou na pasta equivalente do provedor Claude Code "
                "quando habilitado via `--agent`)",
                "",
            )
            text = text.replace(
                "- `.claude/settings.json`: configuração de lifecycle hooks do Claude Code "
                "(`CWD = .agents/`, comandos sem aspas duplas).",
                "- `.claude/settings.json`: configuração de lifecycle hooks do Claude Code "
                '(comandos ancorados em `"${CLAUDE_PROJECT_DIR}/.harness/..."`).',
            )
            text = text.replace(
                "`researcher` em `flash` e ao `implementer` em `Gemini Helium (High)`",
                "`researcher` em `haiku` e ao `implementer` em `sonnet`",
            )
            text = text.replace(
                "`researcher` em `flash` e ao `implementer` em `Gemini Helium (Medium)`",
                "`researcher` em `haiku` e ao `implementer` em `sonnet`",
            )
        return _adapt_claude_paths(text)


_DEFAULT_DIALECT = ClaudeDialect()
DIALECTS: dict[str, DialectAdapter] = {
    "claude": _DEFAULT_DIALECT,
}


def get_dialect(provider: str) -> DialectAdapter:
    """Return the registered adapter for `provider`, raising `ValueError` if unknown."""
    try:
        return DIALECTS[provider]
    except KeyError as exc:
        supported = ", ".join(sorted(DIALECTS))
        raise ValueError(f"unsupported provider `{provider}` (supported: {supported})") from exc


def register_dialect(adapter: DialectAdapter) -> None:
    """Register or replace a provider dialect adapter in `DIALECTS`."""
    DIALECTS[adapter.name] = adapter


def detect_providers(root: Path, configured: Sequence[str] = ()) -> tuple[str, ...]:
    """Detect active providers under `root`, honoring `configured` when non-empty."""
    if configured:
        seen: list[str] = []
        for provider in configured:
            if provider not in DIALECTS:
                supported = ", ".join(sorted(DIALECTS))
                raise ValueError(f"unsupported provider `{provider}` (supported: {supported})")
            if provider not in seen:
                seen.append(provider)
        return tuple(seen)
    found: list[str] = []
    for provider in SUPPORTED_PROVIDERS:
        adapter = DIALECTS[provider]
        if (root / adapter.hooks_rel).is_file() or (root / adapter.agent_dir).is_dir():
            found.append(provider)
    return tuple(found) if found else ("claude",)


def active_hooks_rels(root: Path, configured: Sequence[str] = ()) -> tuple[str, ...]:
    """Return relative hooks file paths for all active providers under `root`."""
    return tuple(DIALECTS[provider].hooks_rel for provider in detect_providers(root, configured))


# Backward-compatible module-level aliases delegating to Claude CodeDialect.
def load(data: bytes) -> dict[str, object]:
    return _DEFAULT_DIALECT.load(data)


def kit_items(doc: dict[str, object]) -> list[dict[str, object]]:
    return _DEFAULT_DIALECT.kit_items(doc)


def strip_kit(doc: dict[str, object]) -> dict[str, object]:
    return _DEFAULT_DIALECT.strip_kit(doc)


def insert_kit(stripped: dict[str, object], rendered: dict[str, object]) -> dict[str, object]:
    return _DEFAULT_DIALECT.insert_kit(stripped, rendered)


def rewrite_command_for_layout(command: str, layout: config.Layout = config.SOURCE_LAYOUT) -> str:
    return _DEFAULT_DIALECT.rewrite_command_for_layout(command, layout)


def rewrite_doc_for_layout(
    doc: dict[str, object], layout: config.Layout = config.SOURCE_LAYOUT
) -> dict[str, object]:
    return _DEFAULT_DIALECT.rewrite_doc_for_layout(doc, layout)


def add_pack_hooks(
    doc: dict[str, object],
    packs: Sequence[config.Pack],
    *,
    layout: config.Layout | None = None,
) -> None:
    _DEFAULT_DIALECT.add_pack_hooks(doc, packs, layout=layout)


def dump(doc: dict[str, object]) -> bytes:
    return _DEFAULT_DIALECT.dump(doc)


def walk(doc: dict[str, object]) -> tuple[list[HookEntry], list[str]]:
    return _DEFAULT_DIALECT.walk(doc)


def top_level_errors(doc: dict[str, object]) -> list[str]:
    return _DEFAULT_DIALECT.top_level_errors(doc)


def third_party_errors(entry: HookEntry) -> list[str]:
    return _DEFAULT_DIALECT.third_party_errors(entry)


def guidance_set(path: Path, root: Path) -> tuple[list[Path], list[str]]:
    return _DEFAULT_DIALECT.guidance_set(path, root)
