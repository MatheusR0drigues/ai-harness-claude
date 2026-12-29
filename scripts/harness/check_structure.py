"""Architecture-fitness gate for the Claude Code harness layout (stdlib only).

Checks the guidance and wiring that Claude Code reads; no other IDE layout is required:
- CLAUDE.md (and harness/templates/CLAUDE.md when present): exists, <= 200 lines, has the PT-BR
  sections of the template (accented or unaccented spellings).
- .claude/rules/*.md (optional): flat YAML front matter, valid trigger, < 24000 bytes.
- .claude/skills/<name>/SKILL.md (optional): name = folder, lowercase-hyphen, description length.
- .claude/hooks.json (required): `{group: {Event: [...]}}`, every harness call is
  `python ../scripts/harness/cli.py hook <event> --agent claude` without double quotes,
  all six harness events are wired, tool events use `"matcher": ""`.
- Every repository path quoted in backticks in CLAUDE.md, README.md, .claude/ and docs/*.md
  exists (the preserved Stage-1 catalogs are excluded).
- harness/packs/*/pack.toml load with `config.load_pack`.
- plugin/ (only when plugin/plugin.json exists): manifest, forbidden files, rules, skills,
  native subagents, shared scripts identical to scripts/harness/.
- No private-domain or other-IDE leaks in plugin/ and harness/templates/.

Usage: python scripts/harness/check_structure.py
Exit code: 0 when valid, 1 otherwise.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import sys
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import config
import dialect
import mcp_catalog

REPO_ROOT = config.REPO_ROOT
AGENTS_MAX_LINES = 200
AGENTS_MAX_BYTES = 24_000
AGENTS_TEMPLATE = "harness/templates/CLAUDE.md"
REQUIRED_SECTIONS = (
    "## Projeto",
    "## Stack",
    "## Comandos",
    "## Topologia do Repositório",
    "## Convenções Críticas",
    "## Comportamento do Agente",
    "## Fluxo de Trabalho",
    "## Critério de Pronto",
    "## Mapa de Conhecimento",
)
SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SKILL_NAME_MAX = 64
DESCRIPTION_MIN, DESCRIPTION_MAX = 30, 1024
RULE_TRIGGERS = ("always_on", "model_decision", "glob", "manual")
RULE_MAX_BYTES = 24_000  # Claude Code truncates rule files at 24 KB: stay strictly below
PATH_REF = re.compile(
    r"`((?:\.claude|\.claude|\.harness|scripts|tests|docs|harness|tools|plugin|specs|contracts|schemas)/[^`\s<>*{}]*)`"
)
MD_LINK_REF = re.compile(r"\]\(([^)\s]+)\)")
STANDALONE_OPTIONAL_PREFIXES = (
    "specs/",
    "tests/harness/",
    "contracts/",
    "schemas/",
    "docs/context/",
    "docs/adr/",
    "docs/links.txt",
    "plugin/",
    ".claude/mcp_config.json",
)
PROJECT_RULE_FILES = frozenset(f"{name}.md" for name in config.INIT_TEMPLATE_NAMES)

HOOKS_FILE = dialect.CLAUDE_HOOKS_REL
CLI = "scripts/harness/cli.py"
_KNOWN_CLI_RELS = (
    (config.SOURCE_LAYOUT.runtime_rel / "cli.py").as_posix(),
    (config.DOTDIR_LAYOUT.runtime_rel / "cli.py").as_posix(),
)
AGENT = "claude"
HOOK_EVENTS = dialect.RENDERED_EVENTS  # hook event -> harness CLI event, in render order
TOOL_EVENTS = dialect.TOOL_EVENTS
HOOK_CALL = re.compile(r"\bhook\s+([\w-]+)\s+--agent\s+([\w-]+)")
HARNESS_COMMAND = re.compile(
    r"^python3?\s+\.\./scripts/harness/cli\.py\s+hook\s+[\w-]+\s+--agent\s+claude$"
)
CLAUDE_HOOKS_FILE = dialect.CLAUDE_HOOKS_REL
CLAUDE_AGENT = "claude"
CLAUDE_PROJECT_DIR = dialect.CLAUDE_PROJECT_DIR
CLAUDE_HOOK_EVENTS = dialect.CLAUDE_RENDERED_EVENTS
CLAUDE_AGENT_MODELS = frozenset({"haiku", "sonnet", "inherit"})
CLAUDE_AGENT_TOOLS: dict[str, frozenset[str]] = {
    name: frozenset(tools) for name, tools in dialect.get_dialect("claude").subagent_tools.items()
}
CLAUDE_ANY_AGENT_TOOLS = frozenset(tool for tools in CLAUDE_AGENT_TOOLS.values() for tool in tools)
CLAUDE_WRITE_OR_SHELL_TOOLS = frozenset(
    {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"}
)
CLAUDE_READ_ONLY_AGENTS = frozenset({"researcher", "planner"})
MCP_TOOL_PATTERN = re.compile(r"^mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+$")
CLAUDE_PACK_HOOK_COMMAND_RE = re.compile(
    r'python3? "\$\{CLAUDE_PROJECT_DIR\}/\.harness/packs/[a-z0-9-]+/scripts/'
    r'[A-Za-z0-9_.-]+\.py"(?: --agent claude)?',
    re.ASCII,
)
DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")

PLUGIN = "plugin"
PLUGIN_NAME = "ai-harness"
PLUGIN_FIELDS = ("displayName", "version", "description")
PLUGIN_ROOT_FORBIDDEN = ("hooks.json",)
PLUGIN_ANYWHERE_FORBIDDEN = ("mcp_config.json",)
OTHER_IDE_DIRS = frozenset({".claude", ".kiro", ".codex"})
PLUGIN_FORBIDDEN_DIRS = OTHER_IDE_DIRS
RESERVED_AGENT_NAMES = frozenset({"self", "browser", "research", "deepagent", "review-agent"})
AGENT_TOOLS: dict[str, frozenset[str]] = {
    "researcher": frozenset({"read_file"}),
    "planner": frozenset({"read_file", "search_web"}),
    "implementer": frozenset(
        {"read_file", "edit_file", "write_file", "run_command", "manage_task"}
    ),
    "code-reviewer": frozenset({"read_file", "run_command", "manage_task"}),
    "security-auditor": frozenset({"read_file", "run_command", "manage_task"}),
}
ANY_AGENT_TOOLS = CLAUDE_ANY_AGENT_TOOLS
WRITE_OR_SHELL_TOOLS = frozenset(
    {
        "edit_file",
        "write_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "run_command",
        "send_command_input",
    }
)
AUDITOR_AGENTS = frozenset({"code-reviewer", "security-auditor"})
AGENT_MODELS = frozenset({"inherit", "flash", "flash_lite", "pro"})
VERDICT_TERMS = ("PASS", "FAIL", "blocker", "major", "minor")
SHARED_SCRIPTS = ("check_secrets.py", "validate_spec.py")
CORE_SKILL_NAMES = frozenset(
    {
        "spec-fast-track",
        "spec-driven",
        "review",
        "fix-bug",
        "write-tests",
        "git-worktree-flow",
    }
)
LEAK_TERMS = re.compile(r"(?i)\bAP-00[1-6]\b|\.kiro\b|\.codex\b|\{\{")
PRIVATE_TOKEN_RE = re.compile(r"src/[a-z0-9_-]+/|[a-z0-9]+(?:-[a-z0-9]+)*")
# SHA-256 digests of lowercase private project/client identifiers and internal paths (ADR-0026).
PRIVATE_TOKEN_HASHES = frozenset(
    {
        "24f5c2c2af437a1175c4ff3baff47b06fbc9d95277753d833b1be71f2faf07fd",
        "314718a1579424f5c2d38c27c21f03c2c0028e9f0cf62bd4e503c1ae3c36ac1e",
        "b66f392490c54d546a69585e711e6baf85468d03a9897337a18e2f165124f025",
        "ce815334aa5b6865a49df82651b44fd9e0a660290619bc73b859a68cfced455a",
        "d3a50fe9cd63963b6e4c2637c83d7af0f4b9f16b15c6bc050302d95fea4b2ed9",
        "d43d73447fca72aabcf91917c5f935621d8b903396b42551e8705e8753d90ea0",
    }
)
HINT = (
    "Fix the files listed above. Keep CLAUDE.md a short map (detail goes to rules or skills), "
    "keep every rule below 24000 bytes with valid front matter, wire .claude/hooks.json with "
    "`python ../scripts/harness/cli.py hook <event> --agent claude` (no double quotes) and "
    "keep plugin/ free of private-domain and other-IDE content. Never edit this gate to make it "
    "pass."
)


def parse_front_matter(text: str) -> dict[str, str] | None:
    """Flat `key: value` YAML front matter; None when the file does not start with one."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip().strip("\"'")
    return meta


def body_of(text: str) -> str:
    """Everything after the closing `---` of the front matter (the whole text without one)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[index + 1 :])
    return text


YAML_INDICATORS = tuple("-?:,[]{}#&*!|>'\"%@`")
_YAML_GLOB_WILDCARDS = ("*", "?", "[", "{")


def _raw_front_matter_field(text: str, key: str) -> str | None:
    """Return raw value after `<key>:` inside `--- ... ---` before quote stripping, or None."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None
    for line in lines[1:end]:
        if ":" in line and not line.startswith((" ", "\t", "-")):
            field, value = line.split(":", 1)
            if field.strip() == key:
                return value.strip()
    return None


def _check_globs_value(raw_value: str | None, where: str) -> list[str]:
    """Validate raw `globs:` front-matter value for non-empty patterns and quoted YAML wildcards."""
    if raw_value is None or not raw_value.strip():
        return [f"{where}: trigger glob needs `globs` (comma-separated patterns)"]
    stripped = raw_value.strip()
    is_quoted = len(stripped) >= 2 and stripped[0] in ('"', "'") and stripped[-1] == stripped[0]
    if not is_quoted and any(ch in _YAML_GLOB_WILDCARDS for ch in stripped):
        return [f"{where}: globs with YAML wildcards must be quoted"]
    inner = stripped[1:-1] if is_quoted else stripped
    if not inner.strip() or any(not item.strip() for item in inner.split(",")):
        return [f"{where}: trigger glob needs non-empty `globs` patterns (no empty items)"]
    return []


def yaml_problems(text: str) -> list[str]:
    """Front-matter values that a real YAML parser would reject or misread.

    Claude Code parses front matter with a full YAML parser; an unquoted value containing `: `
    or starting with an indicator character makes the whole block invalid, and the skill, rule
    or subagent silently disappears.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    problems: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line or line.startswith((" ", "\t", "-", "#")):
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if not value or value[0] in "\"'[{" or value in ("|", ">"):
            continue
        if (
            ": " in value
            or value.endswith(":")
            or " #" in value
            or value.startswith(YAML_INDICATORS)
        ):
            problems.append(
                f"`{key}` must be quoted (its value contains `: `, ` #` or a leading "
                "YAML indicator)"
            )
    return problems


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def fold_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _check_agents_file(paths: Sequence[Path], root: Path) -> list[str]:
    """Line and byte limits for each file of the guidance set; required sections in their union.

    `paths[0]` is the guidance file itself, the one named by missing-section errors.
    """
    errors: list[str] = []
    folded: list[str] = []
    for path in paths:
        where = rel(path, root)
        raw_bytes = path.read_bytes()
        if len(raw_bytes) >= AGENTS_MAX_BYTES:
            errors.append(
                f"{where}: {len(raw_bytes)} bytes; guidance file must stay below "
                f"{AGENTS_MAX_BYTES} bytes. Move detail into .claude/rules, plugin rules or skills."
            )
        lines = read(path).splitlines()
        if len(lines) > AGENTS_MAX_LINES:
            errors.append(
                f"{where}: {len(lines)} lines; the limit is {AGENTS_MAX_LINES}. "
                "Move detail into .claude/rules, plugin rules or skills."
            )
        folded += [fold_accents(line) for line in lines]
    where = rel(paths[0], root)
    errors.extend(
        f"{where}: missing section `{section}`"
        for section in REQUIRED_SECTIONS
        if not any(line.startswith(fold_accents(section)) for line in folded)
    )
    return errors


def _active_providers(root: Path) -> tuple[str, ...]:
    """Detect active providers for `root` (source repo itself stays Claude Code)."""
    if (root / PLUGIN / "plugin.json").is_file():
        return ("claude",)
    configured: list[str] = []
    target = config.resolve_config_path(root)
    if target.is_file():
        try:
            data = tomllib.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            data = {}
        project = data.get("project")
        raw_providers = (
            cast(dict[str, object], project).get("providers") if isinstance(project, dict) else None
        )
        if isinstance(raw_providers, list):
            for item in cast(list[object], raw_providers):
                if isinstance(item, str) and item in dialect.DIALECTS and item not in configured:
                    configured.append(item)
    return dialect.detect_providers(root, configured=configured)


def _check_guidance(path: Path, root: Path, *, provider: str = "claude") -> list[str]:
    paths, errors = dialect.get_dialect(provider).guidance_set(path, root)
    return [*errors, *_check_agents_file(paths, root)]


def check_agents_md(root: Path) -> list[str]:
    path = root / "CLAUDE.md"
    if not path.is_file():
        return ["CLAUDE.md: file is missing"]
    return _check_guidance(path, root, provider="claude")


def check_claude_md(root: Path) -> list[str]:
    if "claude" not in _active_providers(root) and not (root / "CLAUDE.md").is_file():
        return []
    path = root / "CLAUDE.md"
    if not path.is_file():
        return ["CLAUDE.md: file is missing"]
    return _check_guidance(path, root, provider="claude")


def check_agents_template(root: Path) -> list[str]:
    """The CLAUDE.md template projected into new repositories obeys the same contract."""
    path = root / AGENTS_TEMPLATE
    return _check_guidance(path, root) if path.is_file() else []


def check_rule_file(path: Path, root: Path) -> list[str]:
    where = rel(path, root)
    data = path.read_bytes()
    errors: list[str] = []
    if len(data) >= RULE_MAX_BYTES:
        errors.append(f"{where}: {len(data)} bytes; a rule must stay below {RULE_MAX_BYTES} bytes")
    text = data.decode("utf-8-sig", errors="replace")
    meta = parse_front_matter(text)
    if meta is None:
        errors.append(f"{where}: must start with a `---` front-matter block")
        return errors
    errors.extend(f"{where}: invalid YAML: {p}" for p in yaml_problems(text))
    trigger = meta.get("trigger", "")
    if trigger not in RULE_TRIGGERS:
        errors.append(f"{where}: trigger must be one of {', '.join(RULE_TRIGGERS)}")
    if trigger == "model_decision" and not meta.get("description"):
        errors.append(f"{where}: trigger model_decision needs a `description`")
    if trigger == "glob":
        errors.extend(_check_globs_value(_raw_front_matter_field(text, "globs"), where))
    return errors


def _parse_claude_front_matter(text: str) -> dict[str, str | list[str]] | None:
    """Flat or list-valued YAML front matter for Claude Code rules."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None
    meta: dict[str, str | list[str]] = {}
    current_key: str | None = None
    for line in lines[1:end]:
        stripped = line.strip()
        if stripped.startswith("- ") and current_key:
            item = stripped[2:].strip().strip("\"'")
            val = meta.get(current_key)
            if isinstance(val, list):
                val.append(item)
            else:
                meta[current_key] = [item]
            continue
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, value = line.split(":", 1)
            current_key = key.strip()
            val_str = value.strip().strip("\"'")
            if val_str == "[]":
                meta[current_key] = []
            elif val_str:
                meta[current_key] = val_str
            else:
                meta[current_key] = []
    return meta


def _check_claude_paths_frontmatter(text: str, where: str) -> list[str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return []
    raw_items: list[str] = []
    found = False
    for idx in range(1, end):
        line = lines[idx]
        if ":" not in line or line.startswith((" ", "\t", "-")):
            continue
        key, value = line.split(":", 1)
        if key.strip() != "paths":
            continue
        found = True
        raw_val = value.strip()
        if raw_val:
            if raw_val.startswith("[") and raw_val.endswith("]"):
                inner = raw_val[1:-1].strip()
                if not inner:
                    return [f"{where}: paths must be a non-empty list"]
                raw_items = [part.strip() for part in inner.split(",")]
            else:
                return [f"{where}: paths must be a non-empty list"]
        else:
            for sub in lines[idx + 1 : end]:
                stripped = sub.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if ":" in sub and not sub.startswith((" ", "\t", "-")):
                    break
                if stripped.startswith("-"):
                    raw_items.append(stripped[1:].strip())
                else:
                    break
            if not raw_items:
                return [f"{where}: paths must be a non-empty list"]
        break
    if not found:
        return []
    errors: list[str] = []
    for raw_item in raw_items:
        if not raw_item:
            errors.append(f"{where}: paths contains an empty item")
            continue
        is_quoted = len(raw_item) >= 2 and raw_item[0] in ('"', "'") and raw_item[-1] == raw_item[0]
        inner_item = raw_item[1:-1] if is_quoted else raw_item
        if not inner_item.strip():
            errors.append(f"{where}: paths contains an empty item")
            continue
        if not is_quoted and any(ch in _YAML_GLOB_WILDCARDS for ch in raw_item):
            errors.append(
                f"{where}: paths item `{raw_item}` with YAML wildcard must be quoted "
                '(e.g. "**/*.py")'
            )
    return errors


def check_claude_rule_file(path: Path, root: Path) -> list[str]:
    where = rel(path, root)
    data = path.read_bytes()
    errors: list[str] = []
    if len(data) >= RULE_MAX_BYTES:
        errors.append(f"{where}: {len(data)} bytes; a rule must stay below {RULE_MAX_BYTES} bytes")
    text = data.decode("utf-8-sig", errors="replace")
    if not text.lstrip().startswith("---"):
        return errors
    meta = _parse_claude_front_matter(text)
    if meta is None:
        errors.append(f"{where}: invalid front-matter block")
        return errors
    errors.extend(f"{where}: invalid YAML: {p}" for p in yaml_problems(text))
    if "trigger" in meta:
        errors.append(f"{where}: trigger is forbidden in Claude Code rules")
    if "globs" in meta:
        errors.append(f"{where}: globs is forbidden in Claude Code rules (use paths:)")
    if "paths" in meta:
        errors.extend(_check_claude_paths_frontmatter(text, where))
    return errors


def check_claude_rules(root: Path) -> list[str]:
    rules_dir = root / ".claude" / "rules"
    if not rules_dir.is_dir():
        return []
    return [
        error
        for path in sorted(rules_dir.rglob("*.md"))
        for error in check_claude_rule_file(path, root)
    ]


def check_skill_folder(folder: Path, root: Path) -> list[str]:
    skill = folder / "SKILL.md"
    where = rel(skill, root)
    if not skill.is_file():
        return [f"{rel(folder, root)}: SKILL.md is missing"]
    text = read(skill)
    meta = parse_front_matter(text)
    if meta is None:
        return [f"{where}: must start with a `---` front-matter block"]
    errors = [f"{where}: invalid YAML: {p}" for p in yaml_problems(text)]
    name = meta.get("name", "")
    if name != folder.name:
        errors.append(f"{where}: name `{name}` must equal the folder name `{folder.name}`")
    if not SKILL_NAME.match(folder.name) or len(folder.name) > SKILL_NAME_MAX:
        errors.append(f"{where}: name must be lowercase letters, digits and hyphens (max 64)")
    description = meta.get("description", "")
    if not DESCRIPTION_MIN <= len(description) <= DESCRIPTION_MAX:
        errors.append(
            f"{where}: description must be {DESCRIPTION_MIN}-{DESCRIPTION_MAX} characters "
            "and say what the skill does and when to use it"
        )
    return errors


def _folders(directory: Path) -> list[Path]:
    return sorted(p for p in directory.iterdir() if p.is_dir()) if directory.is_dir() else []


def check_claude_skills(root: Path) -> list[str]:
    if "claude" not in _active_providers(root) and not (root / ".claude" / "skills").is_dir():
        return []
    return [
        error
        for folder in _folders(root / ".claude" / "skills")
        for error in check_skill_folder(folder, root)
    ]


def _check_claude_agent_tools(name: str, value: str, where: str) -> list[str]:
    tools = [item.strip() for item in value.split(",") if item.strip()]
    if not tools:
        return [f"{where}: missing or empty `tools` list (expected e.g. `Read, Grep, Glob`)"]
    errors: list[str] = []
    mcp_tools = [tool for tool in tools if MCP_TOOL_PATTERN.fullmatch(tool)]
    unknown = [
        tool for tool in tools if tool not in CLAUDE_ANY_AGENT_TOOLS and tool not in mcp_tools
    ]
    if unknown:
        errors.append(
            f"{where}: unknown tools {', '.join(unknown)} "
            f"(known: {', '.join(sorted(CLAUDE_ANY_AGENT_TOOLS))})"
        )
    if name in CLAUDE_READ_ONLY_AGENTS:
        writes = [tool for tool in tools if tool in CLAUDE_WRITE_OR_SHELL_TOOLS]
        if writes:
            errors.append(
                f"{where}: {name} must stay read-only; remove write/shell tools {', '.join(writes)}"
            )
    if name in AUDITOR_AGENTS:
        errors += [
            f"{where}: review agent {name} must not use MCP tool {tool}" for tool in mcp_tools
        ]
    expected = CLAUDE_AGENT_TOOLS.get(name)
    if expected is not None:
        disallowed = [tool for tool in tools if tool not in expected and tool not in unknown]
        if disallowed:
            errors.append(
                f"{where}: tools {', '.join(disallowed)} are not allowed for `{name}` "
                f"(expected: {', '.join(sorted(expected))})"
            )
        missing = sorted(expected - set(tools))
        if missing:
            errors.append(f"{where}: missing required tools for `{name}`: {', '.join(missing)}")
    return errors


def _check_claude_agent(path: Path, root: Path) -> list[str]:
    where = rel(path, root)
    text = read(path)
    meta = parse_front_matter(text)
    if meta is None:
        return [f"{where}: must start with a `---` front-matter block"]
    errors = [f"{where}: invalid YAML: {p}" for p in yaml_problems(text)]
    name = meta.get("name", "")
    if name != path.stem:
        errors.append(f"{where}: name `{name}` must equal the file name `{path.stem}`")
    if name in RESERVED_AGENT_NAMES or path.stem in RESERVED_AGENT_NAMES:
        errors.append(f"{where}: name `{name}` collides with a reserved agent name")
    description = meta.get("description", "")
    if not DESCRIPTION_MIN <= len(description) <= DESCRIPTION_MAX:
        errors.append(
            f"{where}: description must be {DESCRIPTION_MIN}-{DESCRIPTION_MAX} characters"
        )
    if "subagent" in meta:
        errors.append(f"{where}: subagent field is forbidden")
    if "mainAgent" in meta:
        errors.append(f"{where}: mainAgent field is forbidden")
    if "model" in meta:
        model = meta["model"]
        if model not in CLAUDE_AGENT_MODELS:
            errors.append(f"{where}: model `{model}` must be haiku, sonnet or inherit")
    errors += _check_claude_agent_tools(name, meta.get("tools", ""), where)
    body = body_of(text)
    if "send_message" in body:
        errors.append(f"{where}: send_message is forbidden")
    if name in AUDITOR_AGENTS:
        missing = [term for term in VERDICT_TERMS if term not in body]
        if missing:
            errors.append(
                f"{where}: auditor prompt must use the verdict vocabulary PASS | FAIL and "
                f"[blocker | major | minor]; missing {', '.join(missing)}"
            )
    return errors


def check_claude_agents(root: Path) -> list[str]:
    if "claude" not in _active_providers(root) and not (root / ".claude" / "agents").is_dir():
        return []
    agents_dir = root / ".claude" / "agents"
    if not agents_dir.is_dir():
        return []
    return [
        error
        for path in sorted(agents_dir.glob("*.md"))
        for error in _check_claude_agent(path, root)
    ]


def _local_markdown_refs(text: str) -> set[str]:
    """Local file targets of markdown links `[label](target)` (URLs and placeholders excluded)."""
    refs: set[str] = set()
    for raw in MD_LINK_REF.findall(text):
        target = raw.split("#", 1)[0].rstrip(".,:;")
        if (
            not target
            or "://" in target
            or "..." in raw
            or target.startswith(("mailto:", "tel:", "/"))
            or DRIVE_PATH.match(target)
            or any(char in target for char in "<>*{}")
        ):
            continue
        refs.add(target)
    return refs


def guidance_files(root: Path) -> Iterator[Path]:
    providers = _active_providers(root)
    if (root / "CLAUDE.md").is_file():
        yield root / "CLAUDE.md"
    if "claude" in providers and (root / "CLAUDE.md").is_file():
        yield root / "CLAUDE.md"
    if (root / "README.md").is_file():
        yield root / "README.md"
    if "claude" in providers:
        yield from sorted((root / ".claude" / "rules").glob("*.md"))
        yield from sorted((root / ".claude" / "skills").glob("*/**/*.md"))
    if "claude" in providers:
        yield from sorted((root / ".claude" / "rules").rglob("*.md"))
        yield from sorted((root / ".claude" / "skills").glob("*/**/*.md"))
    yield from sorted((root / "docs").glob("*.md"))
    yield from sorted((root / "docs" / "context").glob("*.md"))


def _is_standalone_kit_guidance(path: Path, root: Path) -> bool:
    rel_path = rel(path, root)
    if rel_path.startswith((".claude/skills/", ".claude/skills/")):
        return True
    if rel_path.startswith((".claude/rules/core/", ".claude/rules/packs/")):
        return True
    if rel_path.startswith(".claude/rules/project/"):
        return False
    if rel_path.startswith((".claude/rules/", ".claude/rules/")):
        return path.name not in PROJECT_RULE_FILES
    return False


def check_references(root: Path) -> list[str]:
    errors: list[str] = []
    is_standalone = not (root / PLUGIN / "plugin.json").is_file()
    for path in guidance_files(root):
        text = read(path)
        rel_path = rel(path, root)
        relax_kit = is_standalone and _is_standalone_kit_guidance(path, root)
        refs = {ref.split("::")[0].rstrip(".,:;") for ref in PATH_REF.findall(text)}
        missing_backticks = {
            r
            for r in refs
            if not (root / r).exists()
            and not (is_standalone and r == "docs/adr/")
            and not (relax_kit and r == ".claude/mcp_config.json")
            and not (relax_kit and r.startswith(STANDALONE_OPTIONAL_PREFIXES))
        }
        missing_links = {
            r
            for r in _local_markdown_refs(text)
            if not (path.parent / r).exists()
            and not (root / r).exists()
            and not (
                relax_kit
                and (
                    r.startswith(STANDALONE_OPTIONAL_PREFIXES)
                    or (
                        rel_path.startswith((".claude/skills/", ".claude/skills/"))
                        and r.startswith("../")
                    )
                )
            )
        }
        missing = sorted(missing_backticks | missing_links)
        if missing:
            errors.append(f"{rel_path}: references missing paths: {', '.join(missing)}")
    return errors


def hook_commands(doc: dict[str, object]) -> list[str]:
    """Every command of every handler entry of the hooks document, in document order."""
    entries, _ = dialect.walk(doc)
    return [command for entry in entries for command in entry.commands]


_commands = hook_commands  # former name, kept for tests/harness/test_check_hooks.py


def matchers(data: object, event: str) -> list[str]:
    """Matcher of every entry wired to `event` in the `{group: {Event: [...]}}` hooks shape."""
    found: list[str] = []
    table = cast(dict[str, object], data) if isinstance(data, dict) else {}
    for group in table.values():
        entries = cast(dict[str, object], group).get(event) if isinstance(group, dict) else None
        if isinstance(entries, list):
            for raw in cast(list[object], entries):
                entry = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
                found.append(str(entry.get("matcher", "")))
    return found


def _load_json(path: Path, root: Path, errors: list[str]) -> object | None:
    try:
        return json.loads(read(path))
    except json.JSONDecodeError as exc:
        errors.append(f"{rel(path, root)}: not valid JSON ({exc.msg})")
        return None


def _path_tokens(command: str) -> list[str]:
    """Tokens that name a relative filesystem path (URLs, flags and absolute paths excluded)."""
    tokens: list[str] = []
    for raw in command.split():
        token = raw.strip("\"'")
        if token.startswith(CLAUDE_PROJECT_DIR + "/"):
            token = token[len(CLAUDE_PROJECT_DIR) + 1 :]
        if "/" not in token and "\\" not in token:
            continue
        if token.startswith(("-", "/", "~", "$", "%")) or "://" in token or DRIVE_PATH.match(token):
            continue
        tokens.append(token)
    return tokens


def _cli_rel_for(layout: config.Layout) -> str:
    return (layout.runtime_rel / "cli.py").as_posix()


def _hint(layout: config.Layout) -> str:
    if layout == config.SOURCE_LAYOUT:
        return HINT
    cli_rel = _cli_rel_for(layout)
    return (
        "Fix the files listed above. Keep CLAUDE.md a short map (detail goes to rules or skills), "
        "keep every rule below 24000 bytes with valid front matter, wire .claude/hooks.json with "
        f"`python ../{cli_rel} hook <event> --agent claude` (no double quotes) and "
        "keep plugin/ free of private-domain and other-IDE content. Never edit this gate to make "
        "it pass."
    )


def _claude_harness_command_re(cli_rel: str) -> re.Pattern[str]:
    return re.compile(
        rf'python3? "\$\{{CLAUDE_PROJECT_DIR\}}/{re.escape(cli_rel)}"'
        rf" hook [\w-]+ --agent {re.escape(CLAUDE_AGENT)}",
        re.ASCII,
    )


def _check_claude_command(
    command: str,
    label: str,
    root: Path,
    *,
    cli_rel: str = CLI,
    harness_command: re.Pattern[str] | None = None,
) -> list[str]:
    """Rules every Claude Code hook command obeys (CWD = repository root)."""
    errors: list[str] = []
    expected = _claude_harness_command_re(cli_rel) if harness_command is None else harness_command
    if any(ord(c) < 32 or 127 <= ord(c) <= 159 or (c.isspace() and c != " ") for c in command):
        errors.append(
            f"{label}: commands must not contain control characters or non-ASCII "
            "whitespace (the shell does not split on them)"
        )
    stripped = command.strip(" ")
    allowed_quoted = expected.fullmatch(stripped) or (
        cli_rel == ".harness/runtime/cli.py" and CLAUDE_PACK_HOOK_COMMAND_RE.fullmatch(stripped)
    )
    if '"' in command and not allowed_quoted:
        errors.append(
            f"{label}: commands must contain no double quotes except the kit command "
            f'`python "{CLAUDE_PROJECT_DIR}/{cli_rel}" hook <event> --agent {CLAUDE_AGENT}`'
        )
    for token in _path_tokens(command):
        normalized = token.replace("\\", "/")
        if normalized.endswith(".py") and not (root / normalized).resolve().is_file():
            errors.append(f"{label}: `{token}` does not exist")
    return errors


def _check_claude_harness_call(
    command: str, event: str, matcher: str | None, label: str, *, cli_rel: str = CLI
) -> tuple[str | None, list[str]]:
    errors: list[str] = []
    call = HOOK_CALL.search(command)
    if call is None:
        return None, [
            f"{label}: harness call must be "
            f'`python "{CLAUDE_PROJECT_DIR}/{cli_rel}" hook <event> --agent {CLAUDE_AGENT}`'
        ]
    cli_event, agent = call.groups()
    expected = CLAUDE_HOOK_EVENTS.get(event)
    if expected is None:
        return None, [
            f"{label}: {event} does not call the harness "
            f"(harness events: {', '.join(CLAUDE_HOOK_EVENTS)})"
        ]
    if agent != CLAUDE_AGENT:
        errors.append(f"{label}: command uses --agent {agent}; expected --agent {CLAUDE_AGENT}")
    if cli_event != expected:
        errors.append(f"{label}: {event} must call `hook {expected}`, not `hook {cli_event}`")
    if event in TOOL_EVENTS and matcher != "":
        errors.append(
            f'{label}: {event} entries calling the harness must use "matcher": "" so every tool '
            "(including MCP tools) passes through the guards"
        )
    return (cli_event if not errors else None), errors


def _check_claude_entry(
    entry: dialect.HookEntry,
    root: Path,
    *,
    cli_rel: str = CLI,
    harness_command: re.Pattern[str],
    adapter: dialect.DialectAdapter,
) -> tuple[list[str], int]:
    if entry.owner == "kit":
        errors = [] if entry.commands else [f"{entry.label}: declares no `command`"]
    else:
        errors = adapter.third_party_errors(entry)
    calls = 0
    for command in entry.commands:
        normalized_cmd = command.replace("\\", "/")
        calls_cli = cli_rel in normalized_cmd or any(
            candidate in normalized_cmd for candidate in _KNOWN_CLI_RELS
        )
        command_errors: list[str] = []
        if calls_cli or entry.owner == "kit" or adapter.quotes_rule_applies_to_third_party:
            command_errors += _check_claude_command(
                command,
                entry.label,
                root,
                cli_rel=cli_rel,
                harness_command=harness_command,
            )
        if calls_cli:
            harness_event, call_errors = _check_claude_harness_call(
                command, entry.event, entry.matcher, entry.label, cli_rel=cli_rel
            )
            command_errors += call_errors
            if entry.event in CLAUDE_HOOK_EVENTS and (
                cli_rel not in normalized_cmd
                or (not command_errors and not harness_command.fullmatch(command.strip(" ")))
            ):
                migrate_hint = (
                    f"; run `python {cli_rel} init --force` to migrate"
                    if command.strip(" ") in dialect.LEGACY_KIT_COMMANDS
                    else ""
                )
                command_errors.append(
                    f"{entry.label}: harness call must be exactly "
                    f'`python "{CLAUDE_PROJECT_DIR}/{cli_rel}" hook '
                    f"{CLAUDE_HOOK_EVENTS[entry.event]} --agent {CLAUDE_AGENT}`{migrate_hint}"
                )
            if harness_event is not None and not command_errors:
                calls += 1
        errors += command_errors
    return errors, calls


def check_claude_hooks(root: Path) -> list[str]:
    adapter = dialect.get_dialect("claude")
    layout = config.detect_layout(root)
    cli_rel = _cli_rel_for(layout)
    harness_command = _claude_harness_command_re(cli_rel)
    path = root / CLAUDE_HOOKS_FILE
    if not path.is_file():
        return [f"{CLAUDE_HOOKS_FILE}: file is missing (project it with `python {cli_rel} init`)"]
    try:
        doc = adapter.load(path.read_bytes())
    except dialect.HooksFileError as exc:
        return [str(exc)]
    errors = adapter.top_level_errors(doc)
    wired: Counter[str] = Counter()
    entries, shape_errors = adapter.walk(doc)
    for entry in entries:
        entry_errors, calls = _check_claude_entry(
            entry,
            root,
            cli_rel=cli_rel,
            harness_command=harness_command,
            adapter=adapter,
        )
        errors += entry_errors
        wired[entry.event] += calls
    errors += shape_errors
    errors.extend(
        f"{CLAUDE_HOOKS_FILE}: {event} has {wired[event]} harness entries; keep exactly one"
        for event in CLAUDE_HOOK_EVENTS
        if wired[event] > 1
    )
    missing = [
        f"{event} (hook {cli})" for event, cli in CLAUDE_HOOK_EVENTS.items() if not wired[event]
    ]
    if missing:
        errors.append(f"{CLAUDE_HOOKS_FILE}: missing harness events: {', '.join(missing)}")
    return errors


def check_packs(root: Path, *, _packs_tree: _TreeSnapshot | None = None) -> list[str]:
    """Each installed `<packs_rel>/<name>/pack.toml` loads with the config schema."""
    layout = config.detect_layout(root)
    packs_dir = root / layout.packs_rel
    if not packs_dir.is_dir():
        return []
    manifests = (
        sorted(
            p
            for p in _packs_tree.files
            if p.name == config.PACK_FILE and p.parent.parent == packs_dir
        )
        if _packs_tree is not None
        else sorted(packs_dir.glob(f"*/{config.PACK_FILE}"))
    )
    errors: list[str] = []
    for manifest in manifests:
        try:
            config.load_pack(root, manifest.parent.name, layout=layout)
        except config.ConfigError as exc:
            errors.append(f"{rel(manifest, root)}: {exc}")
        rules_dir = manifest.parent / "rules"
        rule_files = (
            sorted(p for p in _packs_tree.files if p.parent == rules_dir and p.suffix == ".md")
            if _packs_tree is not None
            else sorted(rules_dir.glob("*.md"))
            if rules_dir.is_dir()
            else []
        )
        for rule_path in rule_files:
            errors.extend(check_claude_rule_file(rule_path, root))
    return errors


def _find_skill_cycle(graph: dict[str, tuple[str, ...]]) -> list[str] | None:
    """Return the first deterministic `requires_skills` cycle as `[a, ..., a]`, or None."""
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        path.append(node)
        for dep in sorted(graph.get(node, ())):
            if dep not in graph:
                continue
            dep_state = state.get(dep, 0)
            if dep_state == 1:
                return [*path[path.index(dep) :], dep]
            if dep_state == 0:
                cycle = visit(dep)
                if cycle is not None:
                    return cycle
        path.pop()
        state[node] = 2
        return None

    for slug in sorted(graph):
        if state.get(slug, 0) == 0:
            cycle = visit(slug)
            if cycle is not None:
                return cycle
    return None


def check_catalog(
    root: Path,
    *,
    _plugin_tree: _TreeSnapshot | None = None,
    _packs_tree: _TreeSnapshot | None = None,
) -> list[str]:
    """Validate `<catalog_rel>` referential integrity, core skills, and cycles."""
    layout = config.detect_layout(root)
    catalog_rel = layout.catalog_rel.as_posix()
    has_plugin = (root / PLUGIN / "plugin.json").is_file()
    manifest = root / layout.catalog_rel
    if not manifest.is_file():
        return [f"{catalog_rel}: file is missing"] if has_plugin else []
    try:
        catalog = config.load_catalog(root, layout=layout)
    except config.ConfigError as exc:
        return [f"{catalog_rel}: {exc}"]

    errors: list[str] = []
    actual_core = frozenset(
        slug for slug, entry in catalog.skills.items() if entry.regime == "core"
    )
    if actual_core != CORE_SKILL_NAMES:
        missing_core = sorted(CORE_SKILL_NAMES - actual_core)
        extra_core = sorted(actual_core - CORE_SKILL_NAMES)
        parts: list[str] = []
        if missing_core:
            parts.append(f"missing: {', '.join(missing_core)}")
        if extra_core:
            parts.append(f"unexpected: {', '.join(extra_core)}")
        errors.append(f"{catalog_rel}: core regime mismatch ({'; '.join(parts)})")

    for level, prof in sorted(catalog.profiles.items()):
        for skill in prof.skills:
            if skill not in catalog.skills:
                errors.append(
                    f"{catalog_rel}: [profiles.{level}] references unknown skill `{skill}`"
                )

    for slug, entry in sorted(catalog.skills.items()):
        for target in entry.requires_skills:
            if target not in catalog.skills:
                errors.append(
                    f"{catalog_rel}: [skills.{slug}].requires_skills references unknown "
                    f"skill `{target}`"
                )
        for target in entry.composes_with:
            if target not in catalog.skills:
                errors.append(
                    f"{catalog_rel}: [skills.{slug}].composes_with references unknown "
                    f"skill `{target}`"
                )

    cycle = _find_skill_cycle(
        {slug: entry.requires_skills for slug, entry in catalog.skills.items()}
    )
    if cycle is not None:
        errors.append(f"{catalog_rel}: requires_skills dependency cycle: {' -> '.join(cycle)}")

    if has_plugin:
        plugin_skills_dir = root / PLUGIN / "skills"
        folder_names = (
            {d.name for d in _plugin_tree.dirs if d.parent == plugin_skills_dir}
            if _plugin_tree is not None
            else {p.name for p in _folders(plugin_skills_dir)}
        )
        for name in sorted(folder_names - set(catalog.skills)):
            errors.append(f"{PLUGIN}/skills/{name}: orphan skill folder missing from {catalog_rel}")
        for slug in sorted(catalog.skills):
            if not (plugin_skills_dir / slug / "SKILL.md").is_file():
                errors.append(
                    f"{catalog_rel}: skill `{slug}` has no {PLUGIN}/skills/{slug}/SKILL.md"
                )

    packs_dir = root / layout.packs_rel
    if packs_dir.is_dir():
        pack_manifests = (
            sorted(
                p
                for p in _packs_tree.files
                if p.name == config.PACK_FILE and p.parent.parent == packs_dir
            )
            if _packs_tree is not None
            else sorted(packs_dir.glob(f"*/{config.PACK_FILE}"))
        )
        for pack_manifest in pack_manifests:
            try:
                raw_table = cast(dict[str, object], tomllib.loads(read(pack_manifest)))
            except (OSError, tomllib.TOMLDecodeError):
                continue
            pack_obj = raw_table.get("pack")
            if not isinstance(pack_obj, dict):
                continue
            pack_table = cast(dict[str, object], pack_obj)
            skills_obj = pack_table.get("skills")
            if not isinstance(skills_obj, list):
                continue
            where = rel(pack_manifest, root)
            for item in cast(list[object], skills_obj):
                if isinstance(item, str) and item not in catalog.skills:
                    errors.append(f"{where}: pack.skills references unknown catalog skill `{item}`")

    return errors


def check_mcp_catalog(root: Path) -> list[str]:
    """Validate `<mcp_catalog_rel>` and pack recommended_mcps when either is present."""
    layout = config.detect_layout(root)
    if not (root / layout.mcp_catalog_rel).is_file() and (
        not mcp_catalog.pack_declares_recommended_mcps(root, layout=layout)
    ):
        return []
    return mcp_catalog.validate_mcp_catalog(root, layout=layout)


def _check_plugin_manifest(plugin: Path, root: Path) -> list[str]:
    manifest = plugin / "plugin.json"
    where = rel(manifest, root)
    errors: list[str] = []
    data = _load_json(manifest, root, errors)
    if data is None:
        return errors
    if not isinstance(data, dict):
        return [f"{where}: must be a JSON object"]
    table = cast(dict[str, object], data)
    if table.get("name") != PLUGIN_NAME:
        errors.append(f'{where}: "name" must be "{PLUGIN_NAME}"')
    for field in PLUGIN_FIELDS:
        value = table.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f'{where}: "{field}" must be a non-empty string')
    return errors


@dataclass(frozen=True, slots=True)
class _TreeSnapshot:
    """Single-pass filesystem snapshot of a subtree (`os.walk` without pruning)."""

    root: Path
    dirs: tuple[Path, ...]
    files: tuple[Path, ...]
    walk_entries: tuple[tuple[Path, tuple[str, ...], tuple[str, ...]], ...]


def _collect_tree(base: Path) -> _TreeSnapshot:
    dirs: list[Path] = []
    files: list[Path] = []
    walk_entries: list[tuple[Path, tuple[str, ...], tuple[str, ...]]] = []
    for dirpath, dirnames, filenames in os.walk(base):
        cur = Path(dirpath)
        sorted_dirs = tuple(sorted(dirnames))
        sorted_files = tuple(sorted(filenames))
        walk_entries.append((cur, sorted_dirs, sorted_files))
        for name in sorted_dirs:
            dirs.append(cur / name)
        for name in sorted_files:
            files.append(cur / name)
    return _TreeSnapshot(
        root=base,
        dirs=tuple(dirs),
        files=tuple(files),
        walk_entries=tuple(walk_entries),
    )


def _check_plugin_forbidden(
    plugin: Path, root: Path, *, plugin_tree: _TreeSnapshot | None = None
) -> list[str]:
    errors = [
        f"{PLUGIN}/{name}: forbidden in the global plugin (hooks live in .claude/hooks.json)"
        for name in PLUGIN_ROOT_FORBIDDEN
        if (plugin / name).exists()
    ]
    if plugin_tree is None:
        for dirpath, dirnames, filenames in os.walk(plugin):
            base = Path(dirpath)
            for name in sorted([*dirnames, *filenames]):
                where = rel(base / name, root)
                if name in OTHER_IDE_DIRS:
                    errors.append(f"{where}: other-IDE content is out of scope for the plugin")
                elif name in PLUGIN_ANYWHERE_FORBIDDEN:
                    errors.append(
                        f"{where}: MCP servers are configured manually by the user, never shipped "
                        "by the plugin"
                    )
            dirnames[:] = [d for d in dirnames if d not in OTHER_IDE_DIRS]
        return errors

    for base, dirnames, filenames in plugin_tree.walk_entries:
        try:
            rel_parts = base.relative_to(plugin).parts
        except ValueError:
            continue
        if any(part in OTHER_IDE_DIRS for part in rel_parts):
            continue
        for name in sorted([*dirnames, *filenames]):
            where = rel(base / name, root)
            if name in OTHER_IDE_DIRS:
                errors.append(f"{where}: other-IDE content is out of scope for the plugin")
            elif name in PLUGIN_ANYWHERE_FORBIDDEN:
                errors.append(
                    f"{where}: MCP servers are configured manually by the user, never shipped "
                    "by the plugin"
                )
    return errors


def _check_plugin_rules(
    plugin: Path, root: Path, *, plugin_tree: _TreeSnapshot | None = None
) -> list[str]:
    rules = plugin / "rules"
    agents = rules / "CLAUDE.md"
    errors: list[str] = []
    if not agents.is_file():
        errors.append(f"{rel(agents, root)}: file is missing")
    else:
        text = read(agents)
        where = rel(agents, root)
        if parse_front_matter(text) is not None or text.lstrip().startswith("---"):
            errors.append(f"{where}: must not have YAML front matter (standalone rule)")
        agent_bytes = agents.read_bytes()
        if len(agent_bytes) >= AGENTS_MAX_BYTES:
            errors.append(
                f"{where}: {len(agent_bytes)} bytes; guidance file must stay below "
                f"{AGENTS_MAX_BYTES} bytes"
            )
        line_count = len(text.splitlines())
        if line_count > AGENTS_MAX_LINES:
            errors.append(f"{where}: {line_count} lines; the limit is {AGENTS_MAX_LINES}")
    rule_files = (
        sorted(p for p in plugin_tree.files if p.parent == rules and p.suffix == ".md")
        if plugin_tree is not None
        else sorted(rules.glob("*.md"))
    )
    for path in rule_files:
        if path.name != "CLAUDE.md":
            errors += check_claude_rule_file(path, root)
    return errors


def _relative_refs(text: str) -> set[str]:
    """`../` targets of markdown links and of backtick spans that start with `../`.

    Only spans that begin with the path count: a quoted command such as
    `python ../scripts/harness/cli.py ...` is relative to another directory (.claude/).
    Placeholders (`<`, `>`, `*`, `{`, `}`) are ignored.
    """
    candidates: list[str] = re.findall(r"\]\((\.\./[^)\s]+)\)", text)
    candidates += [span.split()[0] for span in re.findall(r"`(\.\./[^`\n]*)`", text)]
    refs: set[str] = set()
    for candidate in candidates:
        target = candidate.split("#", 1)[0].rstrip(".,:;")
        if target and not any(char in target for char in "<>*{}"):
            refs.add(target)
    return refs


def _check_plugin_skills(
    plugin: Path, root: Path, *, plugin_tree: _TreeSnapshot | None = None
) -> list[str]:
    skills = plugin / "skills"
    errors: list[str] = []
    resolved_plugin = plugin.resolve()
    skill_folders = (
        sorted(d for d in plugin_tree.dirs if d.parent == skills)
        if plugin_tree is not None
        else _folders(skills)
    )
    for folder in skill_folders:
        errors += check_skill_folder(folder, root)
        skill = folder / "SKILL.md"
        if not skill.is_file():
            continue
        for ref in sorted(_relative_refs(read(skill))):
            target = (folder / ref).resolve()
            if not target.is_relative_to(resolved_plugin):
                errors.append(
                    f"{rel(skill, root)}: `{ref}` escapes plugin/ and breaks once the plugin is "
                    "installed globally"
                )
            elif not target.exists():
                errors.append(f"{rel(skill, root)}: `{ref}` does not exist")
    if skills.is_dir():
        py_files = (
            sorted(p for p in plugin_tree.files if p.suffix == ".py" and p.is_relative_to(skills))
            if plugin_tree is not None
            else sorted(skills.rglob("*.py"))
        )
        errors.extend(
            f"{rel(path, root)}: scripts live once in plugin/scripts/, never inside a skill"
            for path in py_files
        )
    return errors


def parse_inline_list(value: str) -> list[str] | None:
    """Items of an inline YAML list `[a, b]`; None when `value` is not an inline list."""
    stripped = value.strip()
    if not (stripped.startswith("[") and stripped.endswith("]")):
        return None
    inner = stripped[1:-1].strip()
    if not inner:
        return []
    items = [item.strip().strip("\"'") for item in inner.split(",")]
    return None if any(not item for item in items) else items


def _check_plugin_agent(path: Path, root: Path) -> list[str]:
    return _check_claude_agent(path, root)


def _check_plugin_agents(plugin: Path, root: Path) -> list[str]:
    return [
        error
        for path in sorted((plugin / "agents").glob("*.md"))
        for error in _check_plugin_agent(path, root)
    ]


def _check_plugin_scripts(plugin: Path, root: Path) -> list[str]:
    scripts = plugin / "scripts"
    if not scripts.is_dir():
        return []
    errors: list[str] = []
    for name in SHARED_SCRIPTS:
        copy = scripts / name
        canonical = root / "scripts" / "harness" / name
        if not copy.is_file():
            errors.append(f"{rel(copy, root)}: file is missing")
        elif not canonical.is_file():
            errors.append(f"scripts/harness/{name}: canonical copy is missing")
        elif copy.read_bytes() != canonical.read_bytes():
            errors.append(
                f"{rel(copy, root)}: differs from scripts/harness/{name}; copy the canonical file "
                "byte for byte"
            )
    return errors


def check_plugin(root: Path, *, _plugin_tree: _TreeSnapshot | None = None) -> list[str]:
    plugin = root / PLUGIN
    if not (plugin / "plugin.json").is_file():
        return []
    return [
        *_check_plugin_manifest(plugin, root),
        *_check_plugin_forbidden(plugin, root, plugin_tree=_plugin_tree),
        *_check_plugin_rules(plugin, root, plugin_tree=_plugin_tree),
        *_check_plugin_skills(plugin, root, plugin_tree=_plugin_tree),
        *_check_plugin_agents(plugin, root),
        *_check_plugin_scripts(plugin, root),
    ]


def leak_files(
    root: Path,
    *,
    _plugin_tree: _TreeSnapshot | None = None,
    _packs_tree: _TreeSnapshot | None = None,
) -> list[Path]:
    plugin = root / PLUGIN
    found: list[Path] = []
    if _plugin_tree is not None:
        found += sorted(p for p in _plugin_tree.files if p.suffix in (".md", ".json"))
    elif plugin.is_dir():
        found += sorted(
            p for p in plugin.rglob("*") if p.suffix in (".md", ".json") and p.is_file()
        )
    templates = root / "harness" / "templates"
    if templates.is_dir():
        found += sorted(p for p in templates.iterdir() if p.is_file())
    packs = root / "harness" / "packs"
    if _packs_tree is not None:
        found += sorted(p for p in _packs_tree.files if p.suffix in (".md", ".toml"))
    elif packs.is_dir():
        found += sorted(p for p in packs.rglob("*") if p.suffix in (".md", ".toml") and p.is_file())
    return found


@functools.lru_cache(maxsize=4096)
def _sha256_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def find_line_leaks(line: str) -> list[str]:
    found = {match[0].lower() for match in LEAK_TERMS.finditer(line)}
    for match in PRIVATE_TOKEN_RE.finditer(line.lower()):
        token = match[0]
        if _sha256_token(token) in PRIVATE_TOKEN_HASHES:
            found.add(token)
    return sorted(found)


def check_leaks(
    root: Path,
    *,
    _plugin_tree: _TreeSnapshot | None = None,
    _packs_tree: _TreeSnapshot | None = None,
) -> list[str]:
    errors: list[str] = []
    for path in leak_files(root, _plugin_tree=_plugin_tree, _packs_tree=_packs_tree):
        for number, line in enumerate(read(path).splitlines(), start=1):
            terms = find_line_leaks(line)
            if terms:
                errors.append(
                    f"{rel(path, root)}:{number}: private-domain, other-IDE or unresolved "
                    f"placeholder reference: {', '.join(terms)}"
                )
    return errors


def _enabled_pack_names(root: Path) -> tuple[str, ...]:
    target = config.resolve_config_path(root)
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    packs = data.get("packs")
    enabled = cast(dict[str, object], packs).get("enabled") if isinstance(packs, dict) else None
    if not isinstance(enabled, list):
        return ()
    return tuple(
        item
        for item in cast(list[object], enabled)
        if isinstance(item, str) and config.PACK_ITEM_RE.fullmatch(item) is not None
    )


def _kit_agents(root: Path) -> frozenset[str]:
    layout = config.detect_layout(root)
    reserved_lower = {name.lower() for name in RESERVED_AGENT_NAMES}
    allowed = set(config.CORE_AGENT_NAMES)
    for pack_name in _enabled_pack_names(root):
        manifest = root / layout.packs_rel / pack_name / config.PACK_FILE
        try:
            data = tomllib.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        pack_table = data.get("pack")
        if not isinstance(pack_table, dict):
            continue
        agents = cast(dict[str, object], pack_table).get("agents")
        if isinstance(agents, list):
            for item in cast(list[object], agents):
                if (
                    isinstance(item, str)
                    and config.PACK_ITEM_RE.fullmatch(item) is not None
                    and item.lower() not in reserved_lower
                ):
                    allowed.add(item)
    return frozenset(allowed)


def local_agent_collisions(root: Path, *, providers: Sequence[str] | None = None) -> list[str]:
    active = _active_providers(root) if providers is None else tuple(providers)
    agent_dirs = [root / dialect.get_dialect(provider).agent_dir / "agents" for provider in active]
    existing_dirs = [d for d in agent_dirs if d.is_dir()]
    if not existing_dirs:
        return []
    errors: list[str] = []
    global_map = {name.lower(): name for name in config.GLOBAL_AGENT_NAMES}
    reserved_map = {name.lower(): name for name in RESERVED_AGENT_NAMES}
    overrides = {name.lower() for name in config.agent_overrides(root)}
    kit_agents = _kit_agents(root)

    for agents_dir in existing_dirs:
        for path in sorted(agents_dir.glob("*.md")):
            where = rel(path, root)
            text = read(path)
            meta = parse_front_matter(text)
            fm_name = (
                next((v for k, v in meta.items() if k.lower() == "name"), "").strip()
                if meta
                else ""
            )
            if path.stem in kit_agents and fm_name == path.stem:
                continue

            candidates: list[str] = [path.stem]
            if fm_name and fm_name != path.stem:
                candidates.append(fm_name)

            reported_for_file: set[str] = set()
            for cand in candidates:
                cand_lower = cand.lower()
                if cand_lower in reported_for_file:
                    continue
                if cand_lower in reserved_map:
                    reported_for_file.add(cand_lower)
                    errors.append(
                        f"{where}: local agent `{cand}` collides with reserved agent "
                        f"`{reserved_map[cand_lower]}`"
                    )
                elif cand_lower in global_map:
                    if cand_lower not in overrides:
                        reported_for_file.add(cand_lower)
                        errors.append(
                            f"{where}: local agent `{cand}` collides with global agent "
                            f"`{global_map[cand_lower]}` (declare in [agents].allow_override to "
                            "allow)"
                        )
    return errors


def check_local_agents(root: Path) -> list[str]:
    return local_agent_collisions(root)


CHECKS: tuple[Callable[[Path], list[str]], ...] = (
    check_agents_md,
    check_agents_template,
    check_claude_rules,
    check_claude_skills,
    check_claude_agents,
    check_references,
    check_claude_hooks,
    check_packs,
    check_catalog,
    check_mcp_catalog,
    check_plugin,
    check_leaks,
    check_local_agents,
)


def check_all(root: Path) -> list[str]:
    layout = config.detect_layout(root)
    plugin_dir = root / PLUGIN
    packs_dir = root / layout.packs_rel
    plugin_tree = _collect_tree(plugin_dir) if plugin_dir.is_dir() else None
    packs_tree = _collect_tree(packs_dir) if packs_dir.is_dir() else None
    errors: list[str] = []
    for check in CHECKS:
        if check is check_packs:
            errors.extend(check_packs(root, _packs_tree=packs_tree))
        elif check is check_catalog:
            errors.extend(check_catalog(root, _plugin_tree=plugin_tree, _packs_tree=packs_tree))
        elif check is check_plugin:
            errors.extend(check_plugin(root, _plugin_tree=plugin_tree))
        elif check is check_leaks:
            leak_packs_tree = packs_tree if packs_dir == root / "harness" / "packs" else None
            errors.extend(check_leaks(root, _plugin_tree=plugin_tree, _packs_tree=leak_packs_tree))
        else:
            errors.extend(check(root))
    return errors


def main(argv: Sequence[str] | None = None, root: Path = REPO_ROOT) -> int:
    _ = sys.argv[1:] if argv is None else argv
    errors = check_all(root)
    if not errors:
        print("STRUCTURE VALID")
        return 0
    print(f"STRUCTURE INVALID: {len(errors)} problem(s)")
    for error in errors:
        print(f"  {error}")
    print("--- fix hint ---")
    print(_hint(config.detect_layout(root)))
    return 1


if __name__ == "__main__":
    sys.exit(main())


check_rules = check_claude_rules
check_skills = check_claude_skills
check_agents = check_claude_agents
check_hooks = check_claude_hooks
