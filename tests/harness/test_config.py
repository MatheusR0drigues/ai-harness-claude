"""Tests for the harness.toml and harness/core.toml loader (scripts/harness/config.py)."""

import json
import re
import tomllib
from datetime import date
from pathlib import Path

import audit_deps
import check_structure
import config
import guards
import init
import pytest
from config import ConfigError, Gate
from config_fixtures import write_core, write_pack

VALID = """
[project]
name = "demo"

[packs]
enabled = ["python", "web-ui"]

[secrets]
extra_patterns = [{ name = "demo-token", regex = "demo_[0-9]{8}" }]
exempt_paths = ["docs/"]
safe_values = ["placeholder-value"]

[comments]
include = ["src/**"]
exempt_paths = ["tests/fixtures/"]

[[gates]]
name = "lint"
command = ["python", "-m", "ruff", "check", "."]
hint = "Fix lint."
fast = true
group = "stack"
timeout = 30
requires_glob = "**/*.py"

[[gates]]
name = "tests"
command = ["python", "-m", "pytest"]
hint = "Fix tests."
group = "harness"
"""

CORE = """
[controls]
required_gates = ["secrets"]
required_guards = ["secret_in_write"]

[[gates]]
name = "secrets"
command = ["python", "scripts/harness/check_secrets.py"]
hint = "h"
group = "core"
fast = true
"""


def write(tmp_path: Path, text: str) -> Path:
    write_core(tmp_path)
    for name in ("python", "node", "web-ui"):
        write_pack(tmp_path, name)
    path = tmp_path / "harness.toml"
    path.write_text(text, encoding="utf-8")
    return path


def write_split(tmp_path: Path, project: str) -> Path:
    write_core(tmp_path, CORE)
    for name in ("python", "web-ui"):
        write_pack(tmp_path, name)
    path = tmp_path / "harness.toml"
    path.write_text(project, encoding="utf-8")
    return path


def test_load_valid_config_returns_typed_values(tmp_path: Path) -> None:
    cfg = config.load(write(tmp_path, VALID))

    assert cfg.project_name == "demo"
    assert cfg.packs == ("python", "web-ui")
    assert cfg.exempt_paths == ("docs/",)
    assert cfg.safe_values == ("placeholder-value",)
    assert cfg.comments.include == ("src/**",)
    assert cfg.comments.exempt_paths == ("tests/fixtures/",)
    assert cfg.extra_patterns[0].name == "demo-token"
    assert cfg.extra_patterns[0].regex.search("x demo_12345678 y")
    assert cfg.gates[0] == Gate(
        name="lint",
        command=("python", "-m", "ruff", "check", "."),
        hint="Fix lint.",
        fast=True,
        group="stack",
        timeout=30,
        requires_glob="**/*.py",
    )


def test_gate_defaults_apply_when_optional_keys_are_missing(tmp_path: Path) -> None:
    cfg = config.load(write(tmp_path, VALID))

    assert cfg.gates[1].fast is False
    assert cfg.gates[1].timeout == config.DEFAULT_TIMEOUT
    assert cfg.gates[1].requires_glob == ""


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        config.load(tmp_path / "missing.toml")


def test_invalid_toml_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not valid TOML"):
        config.load(write(tmp_path, "[[gates]\nname="))


@pytest.mark.parametrize(
    ("gate_body", "message"),
    [
        ('command = ["x"]\nhint = "h"\ngroup = "core"', "missing required key `name`"),
        ('name = "g"\ncommand = "x y"\nhint = "h"\ngroup = "core"', "non-empty list of strings"),
        ('name = "g"\ncommand = []\nhint = "h"\ngroup = "core"', "non-empty list of strings"),
        ('name = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "other"', "group must be one of"),
        ('name = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "core"\ntimeout = 0', "positive"),
        ('name = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "core"\nfast = "yes"', "boolean"),
        (
            'name = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "core"\nrequires_glob = ""',
            "non-empty",
        ),
        ('name = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "core"\nshell = true', "unknown key"),
    ],
)
def test_invalid_gate_is_rejected_with_precise_message(
    tmp_path: Path, gate_body: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, f"[[gates]]\n{gate_body}\n"))


def test_unsupported_pack_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unsupported pack `rust`"):
        config.load(write(tmp_path, '[packs]\nenabled = ["rust"]\n'))


def test_duplicate_packs_are_deduplicated_preserving_order(tmp_path: Path) -> None:
    cfg = config.load(write(tmp_path, '[packs]\nenabled = ["python", "node", "python"]\n'))

    assert cfg.packs == ("python", "node")


def test_duplicate_gate_names_are_rejected(tmp_path: Path) -> None:
    gate = '[[gates]]\nname = "g"\ncommand = ["x"]\nhint = "h"\ngroup = "core"\n'

    with pytest.raises(ConfigError, match="duplicate gate name"):
        config.load(write(tmp_path, gate + gate))


def test_unknown_top_level_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unknown key `extras`"):
        config.load(write(tmp_path, "[extras]\nx = 1\n"))


def test_invalid_secret_regex_is_rejected(tmp_path: Path) -> None:
    text = '[secrets]\nextra_patterns = [{ name = "bad", regex = "(" }]\n'

    with pytest.raises(ConfigError, match="invalid regex"):
        config.load(write(tmp_path, text))


def test_untrusted_section_is_parsed(tmp_path: Path) -> None:
    text = '[untrusted]\ninclude = ["docs/**"]\nexempt_paths = ["docs/imported/"]\n'

    cfg = config.load(write(tmp_path, text))

    assert cfg.untrusted.include == ("docs/**",)
    assert cfg.untrusted.exempt_paths == ("docs/imported/",)


def test_untrusted_section_defaults_to_scanning_everything(tmp_path: Path) -> None:
    cfg = config.load(write(tmp_path, VALID))

    assert cfg.untrusted == config.ScanSettings()


def test_unknown_key_in_untrusted_section_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unknown key `patterns`"):
        config.load(write(tmp_path, "[untrusted]\npatterns = []\n"))


def test_untrusted_include_must_be_a_list_of_strings(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="untrusted.include must be a non-empty list"):
        config.load(write(tmp_path, '[untrusted]\ninclude = "docs/**"\n'))


def test_repository_harness_toml_is_valid() -> None:
    cfg = config.load()

    assert cfg.project_name == "ai-harness"
    assert cfg.gates, "harness.toml must declare gates"


def test_core_gates_run_before_project_gates(tmp_path: Path) -> None:
    cfg = config.load(write_split(tmp_path, VALID))

    assert [g.name for g in cfg.gates] == ["secrets", "lint", "tests"]
    assert cfg.project_name == "demo"


def test_project_cannot_redefine_a_core_gate(tmp_path: Path) -> None:
    project = '[[gates]]\nname = "secrets"\ncommand = ["true"]\nhint = "h"\ngroup = "stack"\n'

    with pytest.raises(ConfigError, match="gate `secrets` is a core gate"):
        config.load(write_split(tmp_path, project))


def test_project_controls_add_to_the_core_baseline(tmp_path: Path) -> None:
    project = '[controls]\nrequired_gates = ["lint"]\nrequired_guards = []\n'

    cfg = config.load(write_split(tmp_path, project))

    assert cfg.controls.required_gates == ("secrets", "lint")
    assert cfg.controls.required_guards == ("secret_in_write",)


def test_missing_core_file_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "harness.toml"
    path.write_text(VALID, encoding="utf-8")

    with pytest.raises(ConfigError, match=r"core\.toml does not exist"):
        config.load(path)


PACK_GATE = """
[[gates]]
name = "py-lint"
command = ["uv", "run", "ruff", "check", "."]
hint = "h"
group = "stack"
fast = true
"""


def test_enabled_pack_gates_run_after_core_and_before_project_gates(tmp_path: Path) -> None:
    write_core(tmp_path, CORE)
    write_pack(tmp_path, "python", PACK_GATE)
    path = tmp_path / "harness.toml"
    path.write_text(
        '[packs]\nenabled = ["python"]\n[[gates]]\nname = "own"\ncommand = ["x"]\n'
        'hint = "h"\ngroup = "stack"\n',
        encoding="utf-8",
    )

    cfg = config.load(path)

    assert [g.name for g in cfg.gates] == ["secrets", "py-lint", "own"]


def test_disabled_pack_gates_are_not_loaded(tmp_path: Path) -> None:
    write_core(tmp_path, CORE)
    write_pack(tmp_path, "python", PACK_GATE)
    path = tmp_path / "harness.toml"
    path.write_text("[packs]\nenabled = []\n", encoding="utf-8")

    assert [g.name for g in config.load(path).gates] == ["secrets"]


def test_enabled_pack_without_manifest_is_a_config_error(tmp_path: Path) -> None:
    write_core(tmp_path)
    path = tmp_path / "harness.toml"
    path.write_text('[packs]\nenabled = ["node"]\n', encoding="utf-8")

    with pytest.raises(ConfigError, match="not installed"):
        config.load(path)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (PACK_GATE.replace('"stack"', '"harness"'), 'must use group = "stack"'),
        ('[[hooks]]\nevent = "Bogus"\ncommand = "python x.py"\n', "event must be one of"),
        ('[[hooks]]\nevent = "PreToolUse"\ncommand = \'python "x.py"\'\n', "double quotes"),
        ("extra = 1\n", "unknown key `extra`"),
    ],
)
def test_invalid_pack_manifest_is_rejected(tmp_path: Path, body: str, message: str) -> None:
    write_pack(tmp_path, "python", body)

    with pytest.raises(ConfigError, match=message):
        config.load_pack(tmp_path, "python")


def test_pack_name_must_match_its_folder(tmp_path: Path) -> None:
    path = write_pack(tmp_path, "node")
    path.write_text('[pack]\nname = "python"\ndescription = "x"\n', encoding="utf-8")

    with pytest.raises(ConfigError, match="must equal the folder"):
        config.load_pack(tmp_path, "node")


def test_pack_rule_must_exist_inside_the_pack(tmp_path: Path) -> None:
    path = write_pack(tmp_path, "web-ui")
    path.write_text(
        '[pack]\nname = "web-ui"\ndescription = "x"\nrules = ["../escape.md"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="escapes the pack folder"):
        config.load_pack(tmp_path, "web-ui")


@pytest.mark.parametrize(
    ("project_gate", "message"),
    [
        ("", "pack `node`: gate `py-lint` already defined in pack `python`"),
        (PACK_GATE, "pack `python`: gate `py-lint` already defined in harness/core.toml"),
    ],
)
def test_pack_gate_name_collision_is_rejected(
    tmp_path: Path, project_gate: str, message: str
) -> None:
    write_core(tmp_path, CORE)
    write_pack(tmp_path, "python", PACK_GATE)
    write_pack(tmp_path, "node", PACK_GATE)
    path = tmp_path / "harness.toml"
    path.write_text('[packs]\nenabled = ["python", "node"]\n' + project_gate, encoding="utf-8")

    with pytest.raises(ConfigError, match=message):
        config.load(path)


def test_pack_hooks_are_parsed_with_defaults(tmp_path: Path) -> None:
    write_pack(
        tmp_path,
        "research-guard",
        '[[hooks]]\nevent = "PreToolUse"\ncommand = "python ../x.py"\n',
    )

    pack = config.load_pack(tmp_path, "research-guard")

    assert pack.hooks == (config.PackHook("PreToolUse", "python ../x.py", 30, ""),)


def test_core_file_with_project_keys_is_rejected(tmp_path: Path) -> None:
    write_core(tmp_path, '[project]\nname = "x"\n')
    path = tmp_path / "harness.toml"
    path.write_text(VALID, encoding="utf-8")

    with pytest.raises(ConfigError, match="core.toml: unknown key `project`"):
        config.load(path)


def test_agents_allow_override_parses_and_rejects_unknown(tmp_path: Path) -> None:
    valid_project = (
        '[project]\nname = "demo"\n[agents]\nallow_override = ["researcher", "implementer"]\n'
    )
    cfg = config.load(write(tmp_path, valid_project))
    assert cfg.agents_allow_override == ("researcher", "implementer")
    assert config.agent_overrides(tmp_path) == ("researcher", "implementer")

    core = config.parse({"gates": []})
    project = config.parse({"agents": {"allow_override": ["researcher"]}})
    merged = config.merge(core, project)
    assert merged.agents_allow_override == ("researcher",)

    t1 = tmp_path / "t1"
    t1.mkdir()
    invalid_key_project = '[project]\nname = "demo"\n[agents]\nunknown_key = true\n'
    with pytest.raises(ConfigError, match="agents: unknown key `unknown_key`"):
        config.load(write(t1, invalid_key_project))

    t2 = tmp_path / "t2"
    t2.mkdir()
    invalid_type_project = '[project]\nname = "demo"\n[agents]\nallow_override = "researcher"\n'
    with pytest.raises(
        ConfigError, match="agents.allow_override must be a non-empty list of strings"
    ):
        config.load(write(t2, invalid_type_project))

    t3 = tmp_path / "t3"
    t3.mkdir()
    unknown_agent_project = (
        '[project]\nname = "demo"\n[agents]\nallow_override = ["unknown-agent"]\n'
    )
    with pytest.raises(ConfigError, match="agents.allow_override: unknown agent `unknown-agent`"):
        config.load(write(t3, unknown_agent_project))


def test_global_agent_names_equals_core_agent_names() -> None:
    """Requisito 1.2: GLOBAL_AGENT_NAMES converge para os 5 agentes core."""
    assert config.GLOBAL_AGENT_NAMES == config.CORE_AGENT_NAMES
    assert len(config.GLOBAL_AGENT_NAMES) == 5


@pytest.mark.parametrize(
    "retired_name",
    [
        "azure-architect",
        "claude-architect",
        "databricks-architect",
        "github-architect",
        "powerbi-architect",
    ],
)
def test_allow_override_rejects_retired_specialist_names(retired_name: str) -> None:
    """Requisito 1.3: [agents].allow_override rejeita os 5 nomes aposentados."""
    with pytest.raises(ConfigError) as excinfo:
        config.parse({"agents": {"allow_override": [retired_name]}})

    message = str(excinfo.value)
    assert retired_name in message
    for allowed in sorted(config.CORE_AGENT_NAMES):
        assert allowed in message


# [init] skip_templates (Requisito 8, specs/kit-adoption-compat).
@pytest.mark.parametrize("name", ["AGENTS", "readme"])
def test_skip_templates_rejects_unknown_name(tmp_path: Path, name: str) -> None:
    text = f'[init]\nskip_templates = ["product", "{name}"]\n'

    with pytest.raises(ConfigError) as excinfo:
        config.load(write(tmp_path, text))

    message = str(excinfo.value)
    assert "[init] skip_templates" in message
    assert f"`{name}`" in message


@pytest.mark.parametrize(
    "value", ['"product"', '["product", 1]'], ids=["string", "list-with-integer"]
)
def test_skip_templates_requires_list_of_strings(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        config.load(write(tmp_path, f"[init]\nskip_templates = {value}\n"))

    assert "[init] skip_templates" in str(excinfo.value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [('["product", "tech"]', ("product", "tech")), ("[]", ())],
    ids=["subset", "empty"],
)
def test_skip_templates_accepts_valid_subset(
    tmp_path: Path, value: str, expected: tuple[str, ...]
) -> None:
    cfg = config.load(write(tmp_path, f"[init]\nskip_templates = {value}\n"))

    assert cfg.init_skip_templates == expected


def test_load_supports_external_harness_root_fallback(tmp_path: Path) -> None:
    harness_root = tmp_path / "shared_harness"
    write_core(harness_root, CORE)
    write_pack(
        harness_root,
        "python",
        '[[gates]]\nname = "lint"\ncommand = ["python", "-m", "ruff"]\n'
        'hint = "h"\ngroup = "stack"\n',
    )

    target_repo = tmp_path / "target_repo"
    target_repo.mkdir()
    ext_cfg = tmp_path / "external-harness.toml"
    ext_cfg.write_text(
        '[project]\nname = "external-target"\n\n[packs]\nenabled = ["python"]\n',
        encoding="utf-8",
    )

    cfg = config.load(ext_cfg, harness_root=harness_root)

    assert cfg.project_name == "external-target"
    assert cfg.packs == ("python",)
    assert [g.name for g in cfg.gates] == ["secrets", "lint"]


def _write_plugin_item(root: Path, kind: str, identifier: str) -> None:
    if kind == "skill":
        target = root / "plugin" / "skills" / identifier / "SKILL.md"
    else:
        target = root / "plugin" / "agents" / f"{identifier}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# {identifier}\n", encoding="utf-8")


def test_load_pack_reads_skills_and_agents_with_and_without_plugin(tmp_path: Path) -> None:
    with_plugin = tmp_path / "with-plugin"
    plugin_manifest = with_plugin / "plugin" / "plugin.json"
    plugin_manifest.parent.mkdir(parents=True, exist_ok=True)
    plugin_manifest.write_text("{}", encoding="utf-8")
    _write_plugin_item(with_plugin, "skill", "alpha-skill")
    _write_plugin_item(with_plugin, "skill", "beta-skill")
    _write_plugin_item(with_plugin, "agent", "custom-architect")
    write_pack(
        with_plugin,
        "python",
        'skills = ["alpha-skill", "beta-skill", "alpha-skill"]\n'
        'agents = ["custom-architect", "custom-architect"]\n',
    )

    pack_with = config.load_pack(with_plugin, "python")

    assert pack_with.skills == ("alpha-skill", "beta-skill")
    assert pack_with.agents == ("custom-architect",)

    without_plugin = tmp_path / "without-plugin"
    write_pack(
        without_plugin,
        "node",
        'skills = ["alpha-skill", "beta-skill"]\nagents = ["custom-architect"]\n',
    )
    write_pack(without_plugin, "python")

    pack_without = config.load_pack(without_plugin, "node")
    pack_defaults = config.load_pack(without_plugin, "python")

    assert pack_without.skills == ("alpha-skill", "beta-skill")
    assert pack_without.agents == ("custom-architect",)
    assert pack_defaults.skills == ()
    assert pack_defaults.agents == ()


@pytest.mark.parametrize(
    ("field", "identifier"),
    [("skills", "missing-skill"), ("agents", "missing-agent")],
    ids=["missing-skill", "missing-agent"],
)
def test_load_pack_rejects_missing_skill_or_agent(
    tmp_path: Path, field: str, identifier: str
) -> None:
    plugin_manifest = tmp_path / "plugin" / "plugin.json"
    plugin_manifest.parent.mkdir(parents=True, exist_ok=True)
    plugin_manifest.write_text("{}", encoding="utf-8")
    write_pack(tmp_path, "python", f'{field} = ["{identifier}"]\n')

    with pytest.raises(ConfigError) as excinfo:
        config.load_pack(tmp_path, "python")

    message = str(excinfo.value)
    assert "python" in message
    assert identifier in message


@pytest.mark.parametrize("field", ["skills", "agents"])
@pytest.mark.parametrize(
    "identifier",
    ["../evil", "nested/name", "UpperCase", "-leading", "trailing-", "double--dash", ""],
)
def test_load_pack_rejects_invalid_skill_or_agent_identifier(
    tmp_path: Path, field: str, identifier: str
) -> None:
    write_pack(tmp_path, "python", f'{field} = ["{identifier}"]\n')

    with pytest.raises(ConfigError) as excinfo:
        config.load_pack(tmp_path, "python")

    message = str(excinfo.value)
    assert "unknown key" not in message
    assert "python" in message


@pytest.mark.parametrize(
    ("field", "raw_value"),
    [
        ("skills", '"not-a-list"'),
        ("skills", "[123]"),
        ("agents", '"not-a-list"'),
        ("agents", "[123]"),
    ],
)
def test_load_pack_requires_list_of_strings_for_skills_and_agents(
    tmp_path: Path, field: str, raw_value: str
) -> None:
    write_pack(tmp_path, "python", f"{field} = {raw_value}\n")

    with pytest.raises(ConfigError) as excinfo:
        config.load_pack(tmp_path, "python")

    message = str(excinfo.value)
    assert "unknown key" not in message
    assert f"[pack].{field}" in message


@pytest.mark.parametrize(
    ("pack_name", "expected_agents", "expected_skills"),
    [
        (
            "bi-pbip",
            (),
            ("powerbi-pbip-tmdl", "dataviz-accessibility-darkmode"),
        ),
        (
            "data-engineering",
            (),
            ("medallion-lakeflow", "spark-delta-optimization"),
        ),
        (
            "data-contracts",
            (),
            ("data-contracts-odcs", "schema-drift-gatekeeper"),
        ),
        (
            "web-ui",
            (),
            ("dtcg-design-tokens", "dataviz-accessibility-darkmode", "frontend-visual-craft"),
        ),
        (
            "web-bff",
            (),
            ("modular-monolith-bff", "auth-bff-oauth"),
        ),
        ("research-guard", (), ()),
        ("python", (), ()),
        ("node", (), ()),
        ("terraform", (), ("terraform-iac",)),
        ("azure-cloud", (), ("entra-fabric-oidc", "azure-terraform-waf")),
    ],
)
def test_existing_packs_declare_expected_skills_and_agents(
    pack_name: str,
    expected_agents: tuple[str, ...],
    expected_skills: tuple[str, ...],
) -> None:
    pack = config.load_pack(config.REPO_ROOT, pack_name)

    assert pack.agents == expected_agents
    assert pack.skills == expected_skills


def test_new_packs_ai_engineering_and_github() -> None:
    expected_packs = frozenset(
        {
            "python",
            "node",
            "web-ui",
            "web-bff",
            "research-guard",
            "data-engineering",
            "databricks",
            "data-contracts",
            "bi-pbip",
            "terraform",
            "azure-cloud",
            "ai-engineering",
            "github",
            "chatbot-agents",
            "api-contracts",
            "release-craft",
        }
    )
    expected_core_agents = frozenset(
        {"researcher", "planner", "implementer", "code-reviewer", "security-auditor"}
    )

    supported_packs = config.SUPPORTED_PACKS
    core_agent_names = config.CORE_AGENT_NAMES

    assert supported_packs == expected_packs
    assert core_agent_names == expected_core_agents

    ai_pack = config.load_pack(config.REPO_ROOT, "ai-engineering")
    github_pack = config.load_pack(config.REPO_ROOT, "github")
    chatbot_pack = config.load_pack(config.REPO_ROOT, "chatbot-agents")

    assert ai_pack.agents == ()
    assert ai_pack.skills == ("anthropic-claude-api", "mcp-governance", "secure-rag-design")
    assert github_pack.agents == ()
    assert github_pack.skills == ("pipeline-ci-cd",)
    assert chatbot_pack.rules == ("rules/chatbot-agents.md",)
    assert chatbot_pack.skills == (
        "chatbot-context-memory",
        "chatbot-agent-loop",
        "chatbot-protocols-hitl",
        "chatbot-evals-llmops",
        "mcp-governance",
        "secure-rag-design",
    )


def test_safe_value_patterns_are_compiled(tmp_path: Path) -> None:
    text = '[secrets]\nsafe_value_patterns = ["databricks_[a-z0-9_]+"]\n'

    cfg = config.load(write(tmp_path, text))

    assert cfg.safe_value_patterns[0].fullmatch("databricks_key_name")
    assert cfg.safe_value_patterns[0].fullmatch("databricks_key_name!") is None


def test_safe_value_patterns_default_to_empty(tmp_path: Path) -> None:
    assert config.load(write(tmp_path, "[secrets]\n")).safe_value_patterns == ()


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ('["databricks_[a-z]+", 3]', r"safe_value_patterns\[1\] must be a string"),
        ('["databricks_[a-z]+", "("]', r"safe_value_patterns\[1\] must be a literal prefix"),
    ],
)
def test_invalid_safe_value_patterns_are_rejected_with_index(
    tmp_path: Path, entries: str, message: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = " + entries + "\n"

    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    "entry",
    [
        ".*",
        ".+",
        "(a|a)+$",
        "abc[a-z]+",
        "databricks_[a-z]+[0-9]+",
        r"databricks_\w+",
        r"databricks_[a-z\]]+",
        "databricks_[a-z[0-9]]+",
        "databricks_[a-z]{4294967296}",
        "databricks_[a-z]",
        "databricks_[]+",
    ],
)
def test_safe_value_patterns_outside_the_restricted_grammar_are_rejected(
    tmp_path: Path, entry: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"

    with pytest.raises(ConfigError, match=r"safe_value_patterns\[0\] must be a literal prefix"):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    "entry", ["databricks_[a-z0-9_]+", "vault/[a-z0-9-]{1,64}", "key_[a-z0-9_.]*"]
)
def test_safe_value_patterns_inside_the_restricted_grammar_are_accepted(
    tmp_path: Path, entry: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"

    assert len(config.load(write(tmp_path, text)).safe_value_patterns) == 1


def test_safe_value_pattern_prefix_is_literal_not_a_wildcard(tmp_path: Path) -> None:
    text = "[secrets]\nsafe_value_patterns = ['ab.c[a-z]+']\n"

    pattern = config.load(write(tmp_path, text)).safe_value_patterns[0]

    assert pattern.fullmatch("ab.cdef")
    assert pattern.fullmatch("abXcdef") is None


@pytest.mark.parametrize(
    "entry",
    [
        "abcd[^~]*",
        "abcd[ -~]+",
        "abcd[a&&b]+",
        "abcd[a-z--0]+",
        "abcd[a-Z]+",
        "databricks_[a-z0-9_,]+",
    ],
)
def test_safe_value_pattern_classes_must_be_positive_alphanumeric(
    tmp_path: Path, entry: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"

    with pytest.raises(ConfigError, match=r"safe_value_patterns\[0\] must be a literal prefix"):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    ("entry", "prefix"),
    [
        ("eyJh[A-Za-z0-9]+", "eyJ"),
        ("sk_live_[A-Za-z0-9]+", "sk_live_"),
        ("ya29.[a-z]+", "ya29."),
        ("AKIA[A-Z0-9]+", "AKIA"),
        ("GHP_[a-z0-9]+", "ghp_"),
    ],
)
def test_safe_value_patterns_with_a_known_token_prefix_are_rejected(
    tmp_path: Path, entry: str, prefix: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"
    message = r"safe_value_patterns\[0\] starts with a known token prefix \(" + prefix

    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, text))


def test_safe_value_pattern_that_passes_the_grammar_but_not_the_compiler_is_rejected(
    tmp_path: Path,
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['databricks_[a-z]+', 'abcd[z-a]+']\n"

    with pytest.raises(ConfigError, match=r"safe_value_patterns\[1\] is not a valid regex"):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    ("entry", "prefix"),
    [
        ("sk_l[a-z_A-Z0-9]+", "sk_live_"),
        ("glpa[a-z-]+", "glpat-"),
        ("GITHUB_P[a-z_]+", "github_pat_"),
    ],
)
def test_safe_value_patterns_that_are_a_prefix_of_a_known_token_prefix_are_rejected(
    tmp_path: Path, entry: str, prefix: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"
    message = r"safe_value_patterns\[0\] starts with a known token prefix \(" + prefix

    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize("entry", ["github_repo_[a-z]+", "databricks_[a-z0-9_]+"])
def test_safe_value_patterns_unrelated_to_known_token_prefixes_are_accepted(
    tmp_path: Path, entry: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"

    assert len(config.load(write(tmp_path, text)).safe_value_patterns) == 1


def test_safe_value_pattern_quantifier_rejects_non_ascii_digits(tmp_path: Path) -> None:
    text = "[secrets]\nsafe_value_patterns = ['databricks_[a-z]+', 'abcd[a-z]{٣}']\n"

    with pytest.raises(ConfigError, match=r"safe_value_patterns\[1\] must be a literal prefix"):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    ("entry", "prefix"),
    [
        ("shpat_[a-f0-9]{32}", "shpat_"),
        ("whsec_[A-Za-z0-9]+", "whsec_"),
        ("SG.ab[A-Za-z0-9_.]+", "sg."),
        ("dop_v1_[a-f0-9]+", "dop_v1_"),
        ("xapp-[A-Za-z0-9-]+", "xapp-"),
        ("glsa_[A-Za-z0-9_]+", "glsa_"),
        ("rk_test_[A-Za-z0-9]+", "rk_test_"),
    ],
)
def test_safe_value_patterns_with_a_provider_token_prefix_are_rejected(
    tmp_path: Path, entry: str, prefix: str
) -> None:
    text = "[secrets]\nsafe_value_patterns = ['" + entry + "']\n"
    message = r"safe_value_patterns\[0\] starts with a known token prefix \(" + prefix

    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, text))


def test_load_catalog_validates_canonical_manifest() -> None:
    catalog = config.load_catalog(config.REPO_ROOT)

    assert set(catalog.profiles) == {1, 2, 3}
    assert catalog.profiles[1].skills == ()
    assert catalog.profiles[2].skills == ("repo-map", "pr-impact-analysis")
    assert catalog.profiles[3].skills == (
        "repo-map",
        "pr-impact-analysis",
        "create-specialist",
    )
    assert len(config.SUPPORTED_PACKS) == 16
    assert "databricks" in config.SUPPORTED_PACKS
    assert set(catalog.packs) == config.SUPPORTED_PACKS

    skill_dirs = {p.name for p in (config.REPO_ROOT / "plugin" / "skills").iterdir() if p.is_dir()}
    assert len(skill_dirs) == 52
    assert set(catalog.skills) == skill_dirs

    core_skills = {k for k, v in catalog.skills.items() if v.regime == "core"}
    assert core_skills == check_structure.CORE_SKILL_NAMES
    assert len(core_skills) == 6
    standalone_skills = {k for k, v in catalog.skills.items() if v.regime == "standalone"}
    assert len(standalone_skills) == 18
    assert catalog.skills["harness-setup"].regime == "meta"
    assert catalog.skills["dataops-ci-cd"].regime == "standalone"
    assert catalog.skills["pr-via-rest-api"].regime == "standalone"
    assert catalog.skills["responsible-scraping"].regime == "standalone"
    assert "mcp-governance" in catalog.skills["chatbot-protocols-hitl"].requires_skills

    triage = catalog.skills["ecosystem-audit-triage"]
    assert triage.regime == "standalone"
    assert triage.min_profile == 2
    assert set(triage.composes_with) >= {
        "ecosystem-delivery-orchestrator",
        "cross-repo-handoff",
        "pr-impact-analysis",
        "repo-map",
    }
    assert triage.detect_hints == ("docs/context/ecosystem-contracts.md",)
    assert triage.external_requirements == ("gh (opcional)", "terraform (opcional)")

    delivery = catalog.skills["ecosystem-delivery-orchestrator"]
    assert delivery.regime == "standalone"
    assert delivery.min_profile == 2
    assert set(delivery.composes_with) >= {
        "ecosystem-audit-triage",
        "git-worktree-flow",
        "fix-bug",
        "write-tests",
        "cross-repo-handoff",
        "review",
        "terraform-iac",
        "changelog-patch-notes",
        "product-video-tutorial",
    }
    assert delivery.detect_hints == ("docs/context/ecosystem-contracts.md",)
    assert delivery.external_requirements == ("gh (opcional)", "terraform (opcional)")
    assert "ecosystem-audit-triage" in catalog.skills["cross-repo-handoff"].composes_with
    assert "ecosystem-delivery-orchestrator" in catalog.skills["cross-repo-handoff"].composes_with

    fvc = catalog.skills["frontend-visual-craft"]
    assert fvc.regime == "constellation"
    assert fvc.min_profile == 2
    assert fvc.group == "web-ui"
    assert set(fvc.composes_with) >= {
        "dtcg-design-tokens",
        "dataviz-accessibility-darkmode",
        "verify-app",
        "playwright-edge-synthetic",
    }
    assert fvc.tags
    assert "frontend-visual-craft" in catalog.skills["dtcg-design-tokens"].composes_with
    assert "frontend-visual-craft" in catalog.skills["dataviz-accessibility-darkmode"].composes_with


def test_catalog_has_50_skills_and_24_constellation() -> None:
    """Requisitos 2.4, 3.4 e 7.1: catalogo declara 52 skills (24 constellation, 18 standalone)."""
    catalog = config.load_catalog(config.REPO_ROOT)

    assert len(catalog.skills) == 52
    regimes = [entry.regime for entry in catalog.skills.values()]
    assert regimes.count("core") == 6
    assert regimes.count("profile") == 3
    assert regimes.count("constellation") == 24
    assert regimes.count("standalone") == 18
    assert regimes.count("meta") == 1

    azure_skill = catalog.skills["azure-terraform-waf"]
    assert azure_skill.regime == "constellation"
    assert azure_skill.min_profile == 2
    assert azure_skill.group == "azure-cloud"

    claude_skill = catalog.skills["anthropic-claude-api"]
    assert claude_skill.regime == "constellation"
    assert claude_skill.min_profile == 2
    assert claude_skill.group == "ai-engineering"

    assert check_structure.check_catalog(config.REPO_ROOT) == []


@pytest.mark.parametrize(
    ("toml_body", "match"),
    [
        (None, r"catalog\.toml"),
        ("[unknown]\nx = 1\n", r"unknown"),
        ('[profiles.4]\nname = "x"\ndescription = "y"\n', r"profiles"),
        ('[skills.demo-skill]\nregime = "invalid"\n', r"regime"),
        ('[skills.demo-skill]\nregime = "standalone"\nmin_profile = 0\n', r"min_profile"),
        ('[skills.demo-skill]\nregime = "standalone"\nmin_profile = 4\n', r"min_profile"),
        ('[skills.demo-skill]\nregime = "standalone"\nmin_profile = true\n', r"min_profile"),
        ('[skills.demo-skill]\nregime = "standalone"\nunknown_key = "x"\n', r"unknown_key"),
        ('[skills.Bad_Name]\nregime = "standalone"\n', r"Bad_Name"),
        (
            '[skills.demo-skill]\nregime = "standalone"\nexternal_requirements = [""]\n',
            r"external_requirements must be a non-empty list of strings",
        ),
        (
            '[skills.demo-skill]\nregime = "standalone"\nexternal_requirements = "ffmpeg"\n',
            r"external_requirements must be a non-empty list of strings",
        ),
    ],
)
def test_load_catalog_rejects_invalid_manifests(
    tmp_path: Path, toml_body: str | None, match: str
) -> None:
    if toml_body is not None:
        catalog_path = tmp_path / "harness" / "catalog.toml"
        catalog_path.parent.mkdir(parents=True, exist_ok=True)
        catalog_path.write_text(toml_body, encoding="utf-8")

    with pytest.raises(ConfigError, match=match):
        config.load_catalog(tmp_path)


def test_load_catalog_parses_external_requirements(tmp_path: Path) -> None:
    catalog_path = tmp_path / "harness" / "catalog.toml"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(
        "[skills.demo-skill]\n"
        'regime = "standalone"\n'
        'external_requirements = ["ffmpeg", "playwright>=1.66", "ffmpeg"]\n\n'
        "[skills.plain-skill]\n"
        'regime = "standalone"\n',
        encoding="utf-8",
    )

    loaded = config.load_catalog(tmp_path)

    assert loaded.skills["demo-skill"].external_requirements == ("ffmpeg", "playwright>=1.66")
    assert loaded.skills["plain-skill"].external_requirements == ()


def test_parse_accepts_optional_profile_and_skills() -> None:
    base = config.parse({"project": {"name": "demo"}})
    assert base.profile is None
    assert base.skills == ()

    custom = config.parse(
        {
            "project": {"name": "demo", "profile": 2},
            "skills": {"enabled": ["verify-app", "pr-via-rest-api", "verify-app"]},
        }
    )
    assert custom.profile == 2
    assert custom.skills == ("verify-app", "pr-via-rest-api")


@pytest.mark.parametrize(
    ("bad_data", "match"),
    [
        ({"project": {"name": "demo", "profile": True}}, r"project\.profile"),
        ({"project": {"name": "demo", "profile": 0}}, r"project\.profile"),
        ({"project": {"name": "demo", "profile": 4}}, r"project\.profile"),
        ({"project": {"name": "demo", "profile": "2"}}, r"project\.profile"),
        ({"project": {"name": "demo"}, "skills": {"unknown": []}}, r"skills: unknown key"),
        (
            {"project": {"name": "demo"}, "skills": {"enabled": ["Bad_Skill"]}},
            r"skills\.enabled",
        ),
        ({"project": {"name": "demo"}, "skills": {"enabled": [""]}}, r"skills\.enabled"),
    ],
)
def test_parse_rejects_invalid_profile_and_skills(bad_data: dict[str, object], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        config.parse(bad_data)


def test_config_loads_determinism_scan_settings(tmp_path: Path) -> None:
    default_cfg = config.load(write(tmp_path / "default", VALID))
    assert default_cfg.determinism == config.ScanSettings()

    text = (
        '[determinism]\ninclude = ["api/tests/**/*.py"]\n'
        'exempt_paths = ["api/tests/integration_pg/"]\n'
    )
    cfg = config.load(write(tmp_path / "custom", text))

    assert cfg.determinism == config.ScanSettings(
        include=("api/tests/**/*.py",),
        exempt_paths=("api/tests/integration_pg/",),
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[determinism]\nunknown = ["x"]\n', "unknown key"),
        ('[determinism]\ninclude = "api/tests/**/*.py"\n', r"determinism\.include"),
        ("[determinism]\nexempt_paths = [123]\n", r"determinism\.exempt_paths"),
        ('[determinism]\ninclude = [""]\n', r"determinism\.include"),
        ('determinism = "bad"\n', "determinism must be a table"),
    ],
)
def test_config_rejects_invalid_determinism_section(
    tmp_path: Path, body: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, body))


def test_config_loads_ecosystem_settings(tmp_path: Path) -> None:
    default_cfg = config.load(write(tmp_path / "default", VALID))
    assert default_cfg.ecosystem == config.EcosystemSettings()

    text = (
        '[ecosystem]\nname = "catalog-service"\nrole = "producer"\n'
        'peers = ["public-storefront", "order-worker"]\n'
        'contracts = ["contracts/item.v1.schema.json", "schemas/openapi.json"]\n'
    )
    cfg = config.load(write(tmp_path / "eco", text))
    assert cfg.ecosystem == config.EcosystemSettings(
        name="catalog-service",
        role="producer",
        peers=("public-storefront", "order-worker"),
        contracts=("contracts/item.v1.schema.json", "schemas/openapi.json"),
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[ecosystem]\nname = "catalog-service"\n', "ecosystem.role is required"),
        ('[ecosystem]\nrole = "admin"\n', "ecosystem.role must be one of"),
        ('[ecosystem]\nrole = "peer"\nname = "Bad_Name"\n', "ecosystem.name"),
        ('[ecosystem]\nrole = "peer"\npeers = ["BadPeer"]\n', "ecosystem.peers"),
        ('[ecosystem]\nrole = "producer"\ncontracts = ["/abs/path.json"]\n', "relative POSIX"),
        (
            '[ecosystem]\nrole = "producer"\ncontracts = ["contracts\\\\win.json"]\n',
            "relative POSIX",
        ),
        ('[ecosystem]\nrole = "producer"\ncontracts = ["contracts/../x.json"]\n', r"\.\."),
        ('[ecosystem]\nrole = "producer"\ncontracts = ["src/other.json"]\n', "must start with"),
        ("[ecosystem]\nunknown = 1\n", "unknown key"),
    ],
)
def test_config_rejects_invalid_ecosystem_section(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, body))


def test_detect_layout_source_and_dotdir_by_script_dir(tmp_path: Path) -> None:
    assert config.SOURCE_LAYOUT.name == "source"
    assert config.DOTDIR_LAYOUT.name == "dotdir"
    assert config.detect_layout(tmp_path) == config.SOURCE_LAYOUT
    assert config.detect_layout(tmp_path, script_dir=tmp_path / "scripts" / "harness") == (
        config.SOURCE_LAYOUT
    )
    assert config.detect_layout(tmp_path, script_dir=tmp_path / ".harness" / "runtime") == (
        config.DOTDIR_LAYOUT
    )


@pytest.mark.parametrize(
    "marker_rel",
    [".harness/core.toml", ".harness/config.toml", ".harness/runtime"],
)
def test_detect_layout_dotdir_markers_on_disk(tmp_path: Path, marker_rel: str) -> None:
    target = tmp_path / marker_rel
    if marker_rel.endswith("runtime"):
        target.mkdir(parents=True)
    else:
        target.parent.mkdir(parents=True)
        target.write_text("", encoding="utf-8")

    assert config.detect_layout(tmp_path) == config.DOTDIR_LAYOUT


def test_resolve_config_path_prefers_explicit_then_dotdir_then_legacy(tmp_path: Path) -> None:
    explicit = tmp_path / "custom.toml"
    assert config.resolve_config_path(tmp_path, explicit=explicit) == explicit
    assert config.resolve_config_path(tmp_path) == tmp_path / "harness.toml"

    legacy = tmp_path / "harness.toml"
    legacy.write_text('[project]\nname = "legacy"\n', encoding="utf-8")
    assert config.resolve_config_path(tmp_path) == legacy

    dotdir_cfg = tmp_path / ".harness" / "config.toml"
    dotdir_cfg.parent.mkdir(parents=True)
    dotdir_cfg.write_text('[project]\nname = "dotdir"\n', encoding="utf-8")
    assert config.resolve_config_path(tmp_path) == dotdir_cfg


def test_resolve_config_path_missing_config_in_dotdir_repo_points_to_dotdir(
    tmp_path: Path,
) -> None:
    core = tmp_path / ".harness" / "core.toml"
    core.parent.mkdir(parents=True)
    core.write_text("", encoding="utf-8")

    assert config.resolve_config_path(tmp_path) == tmp_path / ".harness" / "config.toml"


def test_config_load_dotdir_resolves_config_root_without_doubling(tmp_path: Path) -> None:
    dotdir = tmp_path / ".harness"
    (dotdir / "packs" / "python").mkdir(parents=True)
    (dotdir / "core.toml").write_text(CORE, encoding="utf-8")
    (dotdir / "packs" / "python" / "pack.toml").write_text(
        '[pack]\nname = "python"\ndescription = "Python"\n' + PACK_GATE,
        encoding="utf-8",
    )
    cfg_path = dotdir / "config.toml"
    cfg_path.write_text(
        '[project]\nname = "dotdir-app"\n[packs]\nenabled = ["python"]\n'
        '[[gates]]\nname = "own"\ncommand = ["x"]\nhint = "h"\ngroup = "stack"\n',
        encoding="utf-8",
    )

    cfg = config.load(cfg_path)

    assert not (dotdir / ".harness").exists()
    assert cfg.project_name == "dotdir-app"
    assert cfg.packs == ("python",)
    assert [g.name for g in cfg.gates] == ["secrets", "py-lint", "own"]


def test_load_pack_dotdir_allows_missing_rules_dir_but_enforces_traversal(tmp_path: Path) -> None:
    dotdir = tmp_path / ".harness"
    pack_dir = dotdir / "packs" / "chatbot-agents"
    pack_dir.mkdir(parents=True)
    (dotdir / "core.toml").write_text("", encoding="utf-8")
    (pack_dir / "pack.toml").write_text(
        '[pack]\nname = "chatbot-agents"\ndescription = "Chatbot"\n'
        'rules = ["rules/chatbot-agents.md"]\n',
        encoding="utf-8",
    )

    pack = config.load_pack(tmp_path, "chatbot-agents")
    assert pack.rules == ("rules/chatbot-agents.md",)

    pack_explicit = config.load_pack(tmp_path, "chatbot-agents", layout=config.DOTDIR_LAYOUT)
    assert pack_explicit.rules == ("rules/chatbot-agents.md",)

    (pack_dir / "pack.toml").write_text(
        '[pack]\nname = "chatbot-agents"\ndescription = "Chatbot"\nrules = ["../escape.md"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="escapes the pack folder"):
        config.load_pack(tmp_path, "chatbot-agents")


def test_load_pack_requires_rule_file_only_when_plugin_manifest_exists(tmp_path: Path) -> None:
    plugin_manifest = tmp_path / "plugin" / "plugin.json"
    plugin_manifest.parent.mkdir(parents=True)
    plugin_manifest.write_text("{}", encoding="utf-8")
    write_pack(
        tmp_path,
        "chatbot-agents",
        'rules = ["rules/missing.md"]\n',
    )

    with pytest.raises(ConfigError, match="does not exist"):
        config.load_pack(tmp_path, "chatbot-agents")


def test_load_catalog_and_agent_overrides_support_dotdir(tmp_path: Path) -> None:
    dotdir = tmp_path / ".harness"
    dotdir.mkdir(parents=True)
    (dotdir / "core.toml").write_text("", encoding="utf-8")
    (dotdir / "config.toml").write_text(
        '[agents]\nallow_override = ["researcher"]\n', encoding="utf-8"
    )
    (dotdir / "catalog.toml").write_text(
        '[profiles.1]\nname = "P1"\ndescription = "Enxuto"\nskills = []\n',
        encoding="utf-8",
    )

    assert config.agent_overrides(tmp_path) == ("researcher",)
    catalog = config.load_catalog(tmp_path)
    assert catalog.profiles[1].name == "P1"


@pytest.mark.parametrize("harness_mode", ["source", "dotdir"])
@pytest.mark.parametrize("target_mode", ["source", "dotdir"])
def test_config_load_external_harness_root_supports_both_layouts(
    tmp_path: Path, harness_mode: str, target_mode: str
) -> None:
    harness_root = tmp_path / f"harness-{harness_mode}"
    if harness_mode == "dotdir":
        (harness_root / ".harness" / "packs" / "python").mkdir(parents=True)
        (harness_root / ".harness" / "core.toml").write_text(CORE, encoding="utf-8")
        (harness_root / ".harness" / "packs" / "python" / "pack.toml").write_text(
            '[pack]\nname = "python"\ndescription = "Py"\n' + PACK_GATE,
            encoding="utf-8",
        )
    else:
        write_core(harness_root, CORE)
        write_pack(harness_root, "python", PACK_GATE)

    target = tmp_path / f"target-{target_mode}"
    if target_mode == "dotdir":
        cfg_path = target / ".harness" / "config.toml"
        cfg_path.parent.mkdir(parents=True)
    else:
        target.mkdir()
        cfg_path = target / "harness.toml"
    cfg_path.write_text(
        '[project]\nname = "ext"\n[packs]\nenabled = ["python"]\n',
        encoding="utf-8",
    )

    cfg = config.load(cfg_path, harness_root=harness_root)

    assert cfg.project_name == "ext"
    assert [g.name for g in cfg.gates] == ["secrets", "py-lint"]


@pytest.mark.parametrize("role", ["producer", "consumer", "peer"])
def test_ecosystem_legacy_keys_backward_compatible(tmp_path: Path, role: str) -> None:
    text = (
        f'[ecosystem]\nname = "orders-api"\nrole = "{role}"\n'
        'peers = ["billing-api"]\ncontracts = ["contracts/order.schema.json"]\n'
    )
    cfg = config.load(write(tmp_path, text))

    assert cfg.ecosystem == config.EcosystemSettings(
        name="orders-api",
        role=role,
        peers=("billing-api",),
        contracts=("contracts/order.schema.json",),
    )


def test_ecosystem_hybrid_and_edge_fields_parsed(tmp_path: Path) -> None:
    text = (
        '[ecosystem]\nname = "orders-api"\nrole = "hybrid"\n'
        'control_repo = "platform-release"\n'
        'peers = ["billing-api", "storefront", "billing-api"]\n'
        'contracts = ["contracts/order.schema.json"]\n'
        'owned_edges = ["orders-to-storefront", "orders-to-storefront"]\n'
        'consumed_edges = ["billing-to-orders"]\n'
        'communicates_with = ["billing-api", "fraud-engine"]\n'
        'conformance_profiles = ["storefront-v1", "orders-v2"]\n'
    )
    cfg = config.load(write(tmp_path, text))

    assert cfg.ecosystem == config.EcosystemSettings(
        name="orders-api",
        role="hybrid",
        peers=("billing-api", "storefront"),
        contracts=("contracts/order.schema.json",),
        control_repo="platform-release",
        owned_edges=("orders-to-storefront",),
        consumed_edges=("billing-to-orders",),
        communicates_with=("billing-api", "fraud-engine"),
        conformance_profiles=("storefront-v1", "orders-v2"),
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[ecosystem]\nrole = "hybrid"\nextra_key = "x"\n', r"unknown key `extra_key`"),
        (
            '[ecosystem]\nrole = "hybrid"\ncontrol_repo = "Bad_Repo"\n',
            r"ecosystem\.control_repo.*Bad_Repo",
        ),
        (
            '[ecosystem]\nrole = "hybrid"\ncontrol_repo = ""\n',
            r"ecosystem\.control_repo",
        ),
        (
            '[ecosystem]\nrole = "hybrid"\nowned_edges = ["Bad_Edge"]\n',
            r"ecosystem\.owned_edges.*Bad_Edge",
        ),
        (
            '[ecosystem]\nrole = "hybrid"\nconsumed_edges = ["Bad_Edge"]\n',
            r"ecosystem\.consumed_edges.*Bad_Edge",
        ),
        (
            '[ecosystem]\nrole = "hybrid"\ncommunicates_with = ["BadPeer"]\n',
            r"ecosystem\.communicates_with.*BadPeer",
        ),
        (
            '[ecosystem]\nrole = "hybrid"\nconformance_profiles = ["BadProfile"]\n',
            r"ecosystem\.conformance_profiles.*BadProfile",
        ),
    ],
)
def test_ecosystem_rejects_unknown_key_and_non_kebab(
    tmp_path: Path, body: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, body))


def test_ecosystem_rejects_owned_and_consumed_edge_overlap(tmp_path: Path) -> None:
    text = (
        '[ecosystem]\nrole = "hybrid"\n'
        'owned_edges = ["orders-to-storefront", "orders-to-billing"]\n'
        'consumed_edges = ["billing-to-orders", "orders-to-storefront"]\n'
    )
    with pytest.raises(ConfigError, match="orders-to-storefront"):
        config.load(write(tmp_path, text))


@pytest.mark.parametrize(
    "body",
    [
        '[ecosystem]\ncontrol_repo = "platform-release"\n',
        '[ecosystem]\nowned_edges = ["orders-to-storefront"]\n',
        '[ecosystem]\nconsumed_edges = ["billing-to-orders"]\n',
        '[ecosystem]\ncommunicates_with = ["billing-api"]\n',
        '[ecosystem]\nconformance_profiles = ["storefront-v1"]\n',
    ],
)
def test_ecosystem_requires_role_when_new_keys_present(tmp_path: Path, body: str) -> None:
    with pytest.raises(ConfigError, match=r"ecosystem\.role is required"):
        config.load(write(tmp_path, body))


def test_test_integrity_section_is_parsed(tmp_path: Path) -> None:
    text = (
        '[test_integrity]\ninclude = ["tests/**"]\n'
        'exempt_paths = ["tests/legacy/"]\n'
        'protected_fixtures = ["tests/golden/**"]\n'
    )

    cfg = config.load(write(tmp_path, text))

    assert cfg.test_integrity == config.TestIntegritySettings(
        include=("tests/**",),
        exempt_paths=("tests/legacy/",),
        protected_fixtures=("tests/golden/**",),
    )


def test_test_integrity_section_defaults_empty(tmp_path: Path) -> None:
    cfg = config.load(write(tmp_path, VALID))

    assert cfg.test_integrity == config.TestIntegritySettings()
    assert cfg.test_integrity.include == ()
    assert cfg.test_integrity.exempt_paths == ()
    assert cfg.test_integrity.protected_fixtures == ()


def test_test_integrity_unknown_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"test_integrity: unknown key `unknown`"):
        config.load(write(tmp_path, "[test_integrity]\nunknown = []\n"))


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            '[test_integrity]\nprotected_fixtures = "tests/golden/**"\n',
            r"test_integrity\.protected_fixtures",
        ),
        (
            '[test_integrity]\nprotected_fixtures = [""]\n',
            r"test_integrity\.protected_fixtures",
        ),
        (
            '[test_integrity]\nprotected_fixtures = ["   "]\n',
            r"test_integrity\.protected_fixtures",
        ),
        ('test_integrity = "bad"\n', "test_integrity must be a table"),
    ],
)
def test_test_integrity_invalid_field_types_are_rejected(
    tmp_path: Path, body: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(write(tmp_path, body))


def test_guards_docstring_reflects_all_and_confirm_counts() -> None:
    doc = guards.__doc__ or ""
    assert "All eight core guards" not in doc
    assert str(len(guards.ALL)) in doc
    assert str(len(guards.CONFIRM)) in doc
    assert str(len(guards.ALL) + len(guards.CONFIRM)) in doc
    assert "ALL" in doc
    assert "CONFIRM" in doc
    assert "required_guards" in doc


def test_init_usage_lists_all_supported_packs() -> None:
    match = re.search(r"\[--packs ([^\]]+)\]", init.USAGE)
    assert match is not None
    listed_packs = [item.strip() for item in match.group(1).split(",") if item.strip()]
    assert len(listed_packs) == len(config.SUPPORTED_PACKS) == 16
    assert set(listed_packs) == config.SUPPORTED_PACKS
    assert "release-craft" in listed_packs
    assert "databricks" in listed_packs


def test_parse_and_load_audit_exceptions_required_and_optional_keys(tmp_path: Path) -> None:
    text = """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "  No upstream fix yet  "
expires_at = "2026-06-30"

[[audit.exceptions]]
id = "GHSA-abcd-1234-ef56"
reason = "Mitigated at gateway"
expires_at = "2026-07-15"
package = "Pillow"
only_when_unfixed = false
adr = "docs/adr/0072-audit-deps-waivers.md"
"""
    expected = config.AuditSettings(
        exceptions=(
            config.AuditException(
                id="CVE-2026-137940",
                reason="No upstream fix yet",
                expires_at=date(2026, 6, 30),
                package="",
                only_when_unfixed=True,
                adr="",
            ),
            config.AuditException(
                id="GHSA-abcd-1234-ef56",
                reason="Mitigated at gateway",
                expires_at=date(2026, 7, 15),
                package="Pillow",
                only_when_unfixed=False,
                adr="docs/adr/0072-audit-deps-waivers.md",
            ),
        )
    )

    parsed = config.parse(tomllib.loads(text))
    assert parsed.audit == expected
    assert isinstance(parsed.audit.exceptions[0].expires_at, date)

    loaded_legacy = config.load(write(tmp_path, text))
    assert loaded_legacy.audit == expected

    dotdir_root = tmp_path / "dotdir-repo"
    dotdir = dotdir_root / ".harness"
    dotdir.mkdir(parents=True)
    (dotdir / "core.toml").write_text(CORE, encoding="utf-8")
    dotdir_cfg = dotdir / "config.toml"
    dotdir_cfg.write_text(text, encoding="utf-8")
    loaded_dotdir = config.load(dotdir_cfg)
    assert loaded_dotdir.audit == expected


def test_audit_defaults_empty_when_section_or_exceptions_missing(tmp_path: Path) -> None:
    empty_settings = config.AuditSettings(exceptions=())

    assert config.parse({}).audit == empty_settings
    assert config.parse({"audit": {}}).audit == empty_settings
    assert config.parse({"audit": {"exceptions": []}}).audit == empty_settings
    assert config.load(write(tmp_path, VALID)).audit == empty_settings


@pytest.mark.parametrize(
    "raw_toml",
    [
        "[audit]\nunknown = true\n",
        'audit = "not-a-table"\n',
        '[audit]\nexceptions = "not-a-list"\n',
        '[audit]\nexceptions = ["not-a-table"]\n',
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\nextra = "x"\n'
        ),
        '[[audit.exceptions]]\nreason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n',
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\nexpires_at = "2026-06-30"\n',
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\nreason = "No upstream fix yet"\n',
        (
            '[[audit.exceptions]]\nid = 123\nreason = "No upstream fix yet"\n'
            'expires_at = "2026-06-30"\n'
        ),
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\nreason = 123\nexpires_at = "2026-06-30"\n',
    ],
)
def test_parse_audit_rejects_unknown_keys_missing_fields_and_bad_types(raw_toml: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


@pytest.mark.parametrize(
    "vuln_id",
    [
        "CVE-2026-137940",
        "CVE-2024-1234",
        "GHSA-abcd-1234-ef56",
        "PYSEC-2025-42",
    ],
)
def test_parse_audit_exception_id_accepts_allowlist(vuln_id: str) -> None:
    raw_toml = (
        f"[[audit.exceptions]]\nid = {json.dumps(vuln_id)}\n"
        'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
    )

    cfg = config.parse(tomllib.loads(raw_toml))

    assert len(cfg.audit.exceptions) == 1
    assert cfg.audit.exceptions[0].id == vuln_id


@pytest.mark.parametrize(
    "vuln_id",
    [
        "--ignore-vuln",
        "-CVE-2026-1234",
        "CVE-2026-1234 extra",
        " CVE-2026-1234",
        "cve-2026-1234",
        "GHSA-ABCD-1234-EF56",
        "pysec-2025-42",
        "CVE-2026-1234\n",
        "CVE-2026-1234\x00",
        "CVE-2026-123",
        "OSV-2026-1",
        "",
    ],
)
def test_parse_audit_exception_id_rejects_invalid_and_injection(vuln_id: str) -> None:
    raw_toml = (
        f"[[audit.exceptions]]\nid = {json.dumps(vuln_id)}\n"
        'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
    )

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


@pytest.mark.parametrize("reason", ["1234567890", "  1234567890  "])
def test_parse_audit_exception_reason_accepts_min_length(reason: str) -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        f"reason = {json.dumps(reason)}\n"
        'expires_at = "2026-06-30"\n'
    )

    cfg = config.parse(tomllib.loads(raw_toml))

    assert cfg.audit.exceptions[0].reason == "1234567890"


@pytest.mark.parametrize("reason", ["", "          ", "too short", "  123456789  "])
def test_parse_audit_exception_reason_rejects_short_or_blank(reason: str) -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        f"reason = {json.dumps(reason)}\n"
        'expires_at = "2026-06-30"\n'
    )

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


def test_parse_audit_exception_expires_at_accepts_iso_date_string() -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        'reason = "No upstream fix yet"\n'
        'expires_at = "2026-06-30"\n'
    )

    cfg = config.parse(tomllib.loads(raw_toml))

    assert cfg.audit.exceptions[0].expires_at == date(2026, 6, 30)


@pytest.mark.parametrize(
    "raw_expires_at",
    [
        '"2026-02-30"',
        '"2026-06-30T00:00:00Z"',
        "2026-06-30",
        "2026-06-30T00:00:00Z",
        "20260630",
        "true",
    ],
)
def test_parse_audit_exception_expires_at_rejects_invalid_or_non_string(
    raw_expires_at: str,
) -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        'reason = "No upstream fix yet"\n'
        f"expires_at = {raw_expires_at}\n"
    )

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


def test_parse_audit_exception_expires_at_rejects_python_date_object() -> None:
    payload: dict[str, object] = {
        "audit": {
            "exceptions": [
                {
                    "id": "CVE-2026-137940",
                    "reason": "No upstream fix yet",
                    "expires_at": date(2026, 6, 30),
                }
            ]
        }
    }

    with pytest.raises(ConfigError) as excinfo:
        config.parse(payload)

    assert "unknown key `audit`" not in str(excinfo.value)


def test_parse_audit_exception_duplicate_id_rejected() -> None:
    raw_toml = """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "First waiver entry"
expires_at = "2026-06-30"

[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Duplicate waiver entry"
expires_at = "2026-07-15"
"""

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("extra_toml", "field", "expected"),
    [
        ('package = "pillow"', "package", "pillow"),
        ('package = "Pillow"', "package", "Pillow"),
        ('package = "foo_bar.baz-1"', "package", "foo_bar.baz-1"),
        ("only_when_unfixed = true", "only_when_unfixed", True),
        ("only_when_unfixed = false", "only_when_unfixed", False),
        (
            'adr = "docs/adr/0072-audit-deps-waivers.md"',
            "adr",
            "docs/adr/0072-audit-deps-waivers.md",
        ),
    ],
)
def test_parse_audit_exception_optional_fields_accept_valid(
    extra_toml: str,
    field: str,
    expected: object,
) -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        'reason = "No upstream fix yet"\n'
        'expires_at = "2026-06-30"\n'
        f"{extra_toml}\n"
    )

    cfg = config.parse(tomllib.loads(raw_toml))

    assert getattr(cfg.audit.exceptions[0], field) == expected


@pytest.mark.parametrize(
    "extra_toml",
    [
        'package = ""',
        'package = "-pkg"',
        'package = "pillow extra"',
        'only_when_unfixed = "true"',
        "only_when_unfixed = 1",
        'adr = "../etc/passwd"',
        'adr = "docs/adr/../secret.md"',
        'adr = "docs\\\\adr\\\\0001.md"',
        'adr = "/docs/adr/0001.md"',
        'adr = "docs/adr/"',
        'adr = "other/0001.md"',
        'adr = "docs/adr/0001\\n.md"',
        'adr = "docs/adr/0001\\u0000.md"',
    ],
)
def test_parse_audit_exception_optional_fields_reject_invalid(extra_toml: str) -> None:
    raw_toml = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        'reason = "No upstream fix yet"\n'
        'expires_at = "2026-06-30"\n'
        f"{extra_toml}\n"
    )

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)


@pytest.mark.parametrize(
    "raw_toml",
    [
        "",
        "[audit]\nexceptions = []\n",
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\n'
            'expires_at = "2026-06-30"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "GHSA-abcd-1234-ef56"\n'
            'reason = "  Mitigated at edge  "\n'
            'expires_at = "2026-07-15"\n'
            'package = "foo_bar.baz-1"\n'
            "only_when_unfixed = false\n"
            'adr = "docs/adr/0072-audit-deps-waivers.md"\n'
        ),
    ],
)
def test_audit_schema_parity_valid_between_config_and_audit_deps(
    tmp_path: Path, raw_toml: str
) -> None:
    cfg_path = tmp_path / ".harness" / "config.toml"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(raw_toml, encoding="utf-8")

    cfg = config.parse(tomllib.loads(raw_toml))
    loaded = audit_deps.load_exceptions(tmp_path)

    cfg_tuples = tuple(
        (e.id, e.reason, e.expires_at, e.package, e.only_when_unfixed, e.adr)
        for e in cfg.audit.exceptions
    )
    loaded_tuples = tuple(
        (e.id, e.reason, e.expires_at, e.package, e.only_when_unfixed, e.adr) for e in loaded
    )
    assert cfg_tuples == loaded_tuples


@pytest.mark.parametrize(
    "raw_toml",
    [
        "[audit]\nunknown = true\n",
        'audit = "not-a-table"\n',
        '[audit]\nexceptions = "not-a-list"\n',
        '[audit]\nexceptions = ["not-a-table"]\n',
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\nextra = "x"\n'
        ),
        '[[audit.exceptions]]\nreason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n',
        (
            '[[audit.exceptions]]\nid = "--ignore-vuln"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "too short"\nexpires_at = "2026-06-30"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-02-30"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = 2026-06-30\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "First waiver entry"\nexpires_at = "2026-06-30"\n'
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "Duplicate waiver entry"\nexpires_at = "2026-07-15"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\npackage = "-pkg"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
            'only_when_unfixed = "true"\n'
        ),
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
            'adr = "../etc/passwd"\n'
        ),
    ],
)
def test_audit_schema_parity_invalid_between_config_and_audit_deps(
    tmp_path: Path, raw_toml: str
) -> None:
    cfg_path = tmp_path / ".harness" / "config.toml"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(raw_toml, encoding="utf-8")

    with pytest.raises(ConfigError) as excinfo:
        config.parse(tomllib.loads(raw_toml))

    assert "unknown key `audit`" not in str(excinfo.value)

    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)


def test_audit_utf8_bom_parity_between_config_load_and_audit_deps(tmp_path: Path) -> None:
    core_path = tmp_path / ".harness" / "core.toml"
    core_path.parent.mkdir(parents=True, exist_ok=True)
    core_path.write_text(CORE, encoding="utf-8")

    raw_toml = (
        "\ufeff"
        '[[audit.exceptions]]\nid = "GHSA-abcd-1234-ef56"\n'
        'reason = "Mitigated at gateway"\n'
        'expires_at = "2026-07-15"\n'
        'package = "Pillow"\n'
        "only_when_unfixed = false\n"
        'adr = "docs/adr/0072-audit-deps-waivers.md"\n'
    )
    cfg_path = tmp_path / ".harness" / "config.toml"
    cfg_path.write_bytes(raw_toml.encode("utf-8"))

    cfg = config.load(cfg_path)
    loaded = audit_deps.load_exceptions(tmp_path)

    cfg_tuples = tuple(
        (e.id, e.reason, e.expires_at, e.package, e.only_when_unfixed, e.adr)
        for e in cfg.audit.exceptions
    )
    loaded_tuples = tuple(
        (e.id, e.reason, e.expires_at, e.package, e.only_when_unfixed, e.adr) for e in loaded
    )
    assert len(loaded_tuples) == 1
    assert cfg_tuples == loaded_tuples


# [gardening] and [gardening.baseline] (Requisito 1, specs/health-metrics).


def test_gardening_defaults_when_omitted() -> None:
    cfg = config.parse({})

    assert "gardening" in config.TOP_LEVEL_KEYS
    assert cfg.gardening == config.GardeningSettings()
    assert cfg.gardening.prod_include == ()
    assert cfg.gardening.prod_exclude == ()
    assert cfg.gardening.window_days == 30
    assert cfg.gardening.zero_audit_days == 7
    assert cfg.gardening.top_hotspots == 15
    assert cfg.gardening.gardening_branch_prefixes == ("gardening/",)
    assert cfg.gardening.max_files_per_commit == 4
    assert cfg.gardening.max_lines_per_commit == 100
    assert cfg.gardening.baseline == config.GardeningBaseline(
        max_waivers=None,
        max_suppressions=None,
        max_boundary_exceptions=None,
    )

    assert isinstance(config.DEFAULT_PROD_EXCLUDE, tuple)
    assert len(config.DEFAULT_PROD_EXCLUDE) > 0
    for expected in (
        "tests/**",
        "test/**",
        "docs/**",
        "specs/**",
        "*.lock",
        "**/*.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "dist/**",
        "build/**",
        ".harness/**",
        ".claude/**",
        ".claude/**",
        ".git/**",
        ".venv/**",
        "node_modules/**",
    ):
        assert expected in config.DEFAULT_PROD_EXCLUDE


def test_gardening_valid_full_section_and_baseline(tmp_path: Path) -> None:
    text = """
[project]
name = "demo"

[gardening]
prod_include = ["src/**", "lib/**/*.py", "src/**"]
prod_exclude = ["src/generated/**", "src/vendor/**", "src/generated/**"]
window_days = 45
zero_audit_days = 14
top_hotspots = 25
gardening_branch_prefixes = ["gardening/", "chore/garden-", "gardening/", "debt_cleanup/"]
max_files_per_commit = 3
max_lines_per_commit = 80

[gardening.baseline]
max_waivers = 0
max_suppressions = 12
max_boundary_exceptions = 2
"""
    cfg = config.load(write(tmp_path, text))

    assert cfg.gardening == config.GardeningSettings(
        prod_include=("src/**", "lib/**/*.py"),
        prod_exclude=("src/generated/**", "src/vendor/**"),
        window_days=45,
        zero_audit_days=14,
        top_hotspots=25,
        gardening_branch_prefixes=("gardening/", "chore/garden-", "debt_cleanup/"),
        max_files_per_commit=3,
        max_lines_per_commit=80,
        baseline=config.GardeningBaseline(
            max_waivers=0,
            max_suppressions=12,
            max_boundary_exceptions=2,
        ),
    )


@pytest.mark.parametrize(
    ("window_days", "zero_audit_days", "top_hotspots", "max_files", "max_lines", "baseline_val"),
    [
        (7, 1, 1, 1, 1, 0),
        (90, 30, 50, 100, 10000, 5),
    ],
    ids=["lower-bounds", "upper-bounds"],
)
def test_gardening_accepts_exact_boundaries(
    window_days: int,
    zero_audit_days: int,
    top_hotspots: int,
    max_files: int,
    max_lines: int,
    baseline_val: int,
) -> None:
    payload: dict[str, object] = {
        "gardening": {
            "window_days": window_days,
            "zero_audit_days": zero_audit_days,
            "top_hotspots": top_hotspots,
            "max_files_per_commit": max_files,
            "max_lines_per_commit": max_lines,
            "baseline": {
                "max_waivers": baseline_val,
                "max_suppressions": baseline_val,
                "max_boundary_exceptions": baseline_val,
            },
        }
    }

    cfg = config.parse(payload)

    assert cfg.gardening.window_days == window_days
    assert cfg.gardening.zero_audit_days == zero_audit_days
    assert cfg.gardening.top_hotspots == top_hotspots
    assert cfg.gardening.max_files_per_commit == max_files
    assert cfg.gardening.max_lines_per_commit == max_lines
    assert cfg.gardening.baseline == config.GardeningBaseline(
        max_waivers=baseline_val,
        max_suppressions=baseline_val,
        max_boundary_exceptions=baseline_val,
    )


def test_gardening_empty_table_and_empty_baseline_use_defaults() -> None:
    cfg = config.parse({"gardening": {"baseline": {}}})

    assert cfg.gardening == config.GardeningSettings()


@pytest.mark.parametrize(
    ("payload", "field_hint"),
    [
        # Unknown keys in [gardening] and [gardening.baseline]
        ({"gardening": {"command": "ruff"}}, "command"),
        ({"gardening": {"commands": ["ruff", "eslint"]}}, "commands"),
        ({"gardening": {"extra_flag": True}}, "extra_flag"),
        ({"gardening": {"baseline": {"max_large_files": 5}}}, "max_large_files"),
        # Non-table sections
        ({"gardening": "not-a-table"}, "gardening"),
        ({"gardening": []}, "gardening"),
        ({"gardening": {"baseline": "not-a-table"}}, "baseline"),
        ({"gardening": {"baseline": []}}, "baseline"),
        # Booleans rejected in every integer field
        ({"gardening": {"window_days": True}}, "window_days"),
        ({"gardening": {"window_days": False}}, "window_days"),
        ({"gardening": {"zero_audit_days": True}}, "zero_audit_days"),
        ({"gardening": {"zero_audit_days": False}}, "zero_audit_days"),
        ({"gardening": {"top_hotspots": True}}, "top_hotspots"),
        ({"gardening": {"top_hotspots": False}}, "top_hotspots"),
        ({"gardening": {"max_files_per_commit": True}}, "max_files_per_commit"),
        ({"gardening": {"max_files_per_commit": False}}, "max_files_per_commit"),
        ({"gardening": {"max_lines_per_commit": True}}, "max_lines_per_commit"),
        ({"gardening": {"max_lines_per_commit": False}}, "max_lines_per_commit"),
        ({"gardening": {"baseline": {"max_waivers": True}}}, "max_waivers"),
        ({"gardening": {"baseline": {"max_waivers": False}}}, "max_waivers"),
        ({"gardening": {"baseline": {"max_suppressions": True}}}, "max_suppressions"),
        ({"gardening": {"baseline": {"max_suppressions": False}}}, "max_suppressions"),
        ({"gardening": {"baseline": {"max_boundary_exceptions": True}}}, "max_boundary_exceptions"),
        (
            {"gardening": {"baseline": {"max_boundary_exceptions": False}}},
            "max_boundary_exceptions",
        ),
        # Non-integer types in integer fields
        ({"gardening": {"window_days": "30"}}, "window_days"),
        ({"gardening": {"window_days": 30.0}}, "window_days"),
        ({"gardening": {"baseline": {"max_waivers": "0"}}}, "max_waivers"),
        # Out-of-range integer values
        ({"gardening": {"window_days": 6}}, "window_days"),
        ({"gardening": {"window_days": 91}}, "window_days"),
        ({"gardening": {"zero_audit_days": 0}}, "zero_audit_days"),
        ({"gardening": {"zero_audit_days": 31}}, "zero_audit_days"),
        ({"gardening": {"top_hotspots": 0}}, "top_hotspots"),
        ({"gardening": {"top_hotspots": 51}}, "top_hotspots"),
        ({"gardening": {"max_files_per_commit": 0}}, "max_files_per_commit"),
        ({"gardening": {"max_files_per_commit": -1}}, "max_files_per_commit"),
        ({"gardening": {"max_lines_per_commit": 0}}, "max_lines_per_commit"),
        ({"gardening": {"max_lines_per_commit": -5}}, "max_lines_per_commit"),
        ({"gardening": {"baseline": {"max_waivers": -1}}}, "max_waivers"),
        ({"gardening": {"baseline": {"max_suppressions": -1}}}, "max_suppressions"),
        ({"gardening": {"baseline": {"max_boundary_exceptions": -1}}}, "max_boundary_exceptions"),
        # Invalid gardening_branch_prefixes
        ({"gardening": {"gardening_branch_prefixes": []}}, "gardening_branch_prefixes"),
        ({"gardening": {"gardening_branch_prefixes": "gardening/"}}, "gardening_branch_prefixes"),
        ({"gardening": {"gardening_branch_prefixes": [123]}}, "gardening_branch_prefixes"),
        ({"gardening": {"gardening_branch_prefixes": [""]}}, "gardening_branch_prefixes"),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad..prefix/"]}},
            "gardening_branch_prefixes",
        ),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad//prefix/"]}},
            "gardening_branch_prefixes",
        ),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad\\prefix/"]}},
            "gardening_branch_prefixes",
        ),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad prefix/"]}},
            "gardening_branch_prefixes",
        ),
        ({"gardening": {"gardening_branch_prefixes": ["-bad/"]}}, "gardening_branch_prefixes"),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad\nprefix/"]}},
            "gardening_branch_prefixes",
        ),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad\x00prefix"]}},
            "gardening_branch_prefixes",
        ),
        (
            {"gardening": {"gardening_branch_prefixes": ["bad\x7fprefix"]}},
            "gardening_branch_prefixes",
        ),
        ({"gardening": {"gardening_branch_prefixes": ["a" * 65]}}, "gardening_branch_prefixes"),
        # Invalid prod_include / prod_exclude globs
        ({"gardening": {"prod_include": "src/**"}}, "prod_include"),
        ({"gardening": {"prod_include": [""]}}, "prod_include"),
        ({"gardening": {"prod_include": ["src\\app.py"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["/src/**"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["C:/src/**"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["../src/**"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["src/../other/**"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["src/\x00foo.py"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["src/\nfoo.py"]}}, "prod_include"),
        ({"gardening": {"prod_include": ["src/\x7ffoo.py"]}}, "prod_include"),
        ({"gardening": {"prod_exclude": "dist/**"}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": [""]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["src\\gen/**"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["/abs/**"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["C:/src"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["a/../b"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["a\x00b"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["a\nb"]}}, "prod_exclude"),
        ({"gardening": {"prod_exclude": ["a\x7fb"]}}, "prod_exclude"),
    ],
)
def test_gardening_rejects_invalid_keys_types_ranges_and_paths(
    payload: dict[str, object],
    field_hint: str,
) -> None:
    with pytest.raises(ConfigError) as excinfo:
        config.parse(payload)

    message = str(excinfo.value)
    assert "unknown key `gardening`" not in message
    assert field_hint in message


def test_gardening_branch_prefix_length_64_is_accepted() -> None:
    prefix = "a" * 64
    cfg = config.parse({"gardening": {"gardening_branch_prefixes": [prefix]}})

    assert cfg.gardening.gardening_branch_prefixes == (prefix,)


def test_default_prod_exclude_includes_monorepo_test_dirs() -> None:
    """Monorepo subpackage test directories must be excluded from production code."""
    assert "**/tests/**" in config.DEFAULT_PROD_EXCLUDE
    assert "**/test/**" in config.DEFAULT_PROD_EXCLUDE


# [project].providers (unified-multi-provider, req 3.1).


@pytest.mark.parametrize(
    "raw_providers",
    [
        [],
        "claude",
        True,
        [True],
        [""],
        ["cursor"],
        ["claude", "claude"],
        ["claude", "unknown"],
    ],
    ids=[
        "empty-list",
        "bare-string",
        "bool",
        "list-with-bool",
        "empty-string",
        "unsupported",
        "duplicate",
        "mixed-unsupported",
    ],
)
def test_project_providers_rejects_invalid_values(raw_providers: object) -> None:
    with pytest.raises(ConfigError, match="providers") as excinfo:
        config.parse({"project": {"name": "demo", "providers": raw_providers}})

    assert "unknown key" not in str(excinfo.value)
