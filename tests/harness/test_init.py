"""Tests for the local kit installer (scripts/harness/init.py, `cli.py init`)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import check_structure
import check_tamper
import cli
import config
import doctor
import init
import pytest

SOURCE = init.SOURCE_ROOT
KIT_SCRIPTS = sorted(p.name for p in (SOURCE / "scripts" / "harness").glob("*.py"))
PROJECT_OWNED = (
    "CLAUDE.md",
    "harness.toml",
    ".claude/rules/anti-patterns.md",
    ".claude/rules/product.md",
    ".claude/rules/structure.md",
    ".claude/rules/tech.md",
    "docs/adr/0000-template.md",
)


def make_target(tmp_path: Path, name: str = "projeto-demo") -> Path:
    target = tmp_path / name
    target.mkdir()
    (target / ".git").mkdir()  # anchors validate_spec's repository discovery inside tmp_path
    return target


def run_init(target: Path, *args: str) -> int:
    return init.main(["--target", str(target), *args], source=SOURCE, cwd=target)


def files_under(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def test_init_projects_the_complete_local_kit(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target) == 0

    for name in KIT_SCRIPTS:
        copied = target / "scripts" / "harness" / name
        assert copied.read_bytes() == (SOURCE / "scripts" / "harness" / name).read_bytes()
    assert (target / "harness" / "core.toml").read_bytes() == (
        SOURCE / "harness" / "core.toml"
    ).read_bytes()
    assert (target / ".claude" / "settings.json").read_bytes() == (
        SOURCE / "harness" / "templates" / "settings.claude.json"
    ).read_bytes()
    for relative in PROJECT_OWNED:
        assert (target / relative).is_file(), relative
    assert not (target / "harness" / "packs").exists()


def test_init_projects_exactly_the_kit_and_no_repository_history(tmp_path: Path) -> None:
    """Requisito 1.3: ADRs 0001+, research and local [untrusted] exemptions stay in ai-harness."""
    target = make_target(tmp_path)

    assert run_init(target) == 0

    expected = {f"scripts/harness/{name}" for name in KIT_SCRIPTS}
    expected |= {
        "harness/core.toml",
        "harness/baseline.json",
        ".claude/settings.json",
        *PROJECT_OWNED,
    }
    expected.add("harness/catalog.toml")
    expected |= {f".claude/rules/{name}" for name in CORE_RULE_FILES}
    expected |= {f".claude/agents/{name}" for name in CORE_AGENT_FILES}
    expected |= {
        f".claude/skills/{skill}/{p.relative_to(SOURCE / 'plugin' / 'skills' / skill).as_posix()}"
        for skill in CORE_SKILL_DIRS
        for p in (SOURCE / "plugin" / "skills" / skill).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
    }
    assert files_under(target) == expected
    cfg = config.load(target / "harness.toml")
    assert cfg.untrusted.exempt_paths == ()
    assert cfg.exempt_paths == ()


def test_plugin_carries_no_repository_history_or_research() -> None:
    plugin = SOURCE / "plugin"
    files = [p.relative_to(plugin).as_posix().lower() for p in plugin.rglob("*") if p.is_file()]
    history = {"adr", "docs", "research", "specs", "raw"}

    assert [f for f in files if history & set(f.split("/")[:-1])] == []
    assert [f for f in files if Path(f).name.startswith(("0001-", "adr-"))] == []


def test_init_never_generates_distribution_artifacts(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "python,node,web-ui,research-guard") == 0

    written = files_under(target)
    assert ".github/workflows/propagate.yml" not in written
    assert not any(path.startswith((".harness/", ".github/")) for path in written)
    assert not any(part in path for path in written for part in (".agents", ".kiro", ".codex"))


def test_rendered_harness_toml_names_the_project_and_enables_the_packs(tmp_path: Path) -> None:
    target = make_target(tmp_path, "meu-servico")

    assert run_init(target, "--packs", "python,web-ui") == 0

    cfg = config.load(target / "harness.toml")
    assert cfg.project_name == "meu-servico"
    assert cfg.packs == ("python", "web-ui")
    assert any(gate.name == "py-lint" for gate in cfg.gates)


def test_render_harness_toml_accepts_a_crlf_template(tmp_path: Path) -> None:
    """A Windows checkout (core.autocrlf=true) must not hide the `$`-anchored placeholders."""
    template = (SOURCE / "harness" / "templates" / "harness.toml").read_bytes()
    source = tmp_path / "source"
    (source / "harness" / "templates").mkdir(parents=True)
    crlf = template.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    (source / "harness" / "templates" / "harness.toml").write_bytes(crlf)

    rendered = init.render_harness_toml(source, "meu-servico", ("python",))

    assert b"\r" not in rendered
    assert b'name = "meu-servico"\n' in rendered
    assert b'enabled = ["python"]\n' in rendered


def test_only_the_requested_packs_are_installed(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "python") == 0

    assert (target / "harness" / "packs" / "python" / "pack.toml").is_file()
    assert (target / ".claude" / "rules" / "python.md").is_file()
    assert not (target / "harness" / "packs" / "node").exists()
    assert not (target / "harness" / "packs" / "research-guard").exists()
    assert not any(p.suffix == ".pyc" for p in (target / "harness").rglob("*"))


def test_pack_hooks_are_registered_without_double_quotes(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "research-guard") == 0
    data = json.loads((target / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = data["hooks"]["PreToolUse"][0]["hooks"]
    commands = [h["command"] for h in entries]
    pack_cmd = next(c for c in commands if "research_guard.py" in c)
    assert pack_cmd.startswith("python harness/packs/research-guard/")
    assert '"' not in pack_cmd
    assert (target / Path(pack_cmd.split()[1])).resolve().is_file()
    links = (target / "docs" / "links.txt").read_text(encoding="utf-8")
    assert all(line.startswith("#") for line in links.splitlines() if line.strip())
    assert "hooks" in data


@pytest.mark.parametrize(
    "packs",
    [
        (),
        ("python", "node", "web-ui", "research-guard", "data-engineering", "bi-pbip", "terraform"),
    ],
)
def test_projected_repository_passes_check_structure(tmp_path: Path, packs: tuple[str]) -> None:
    target = make_target(tmp_path)
    args = ("--packs", ",".join(packs)) if packs else ()

    assert run_init(target, *args) == 0

    assert check_structure.check_all(target) == []


def test_projected_repository_passes_its_core_gates(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "python,research-guard") == 0

    completed = subprocess.run(
        [sys.executable, str(target / "scripts" / "harness" / "verify.py"), "--group", "core"],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "ALL GATES PASSED" in completed.stdout


def test_dry_run_reports_the_plan_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "node", "--dry-run") == 0

    out = capsys.readouterr().out
    assert "dry-run" in out
    assert "create: scripts/harness/cli.py" in out
    assert "create: harness/packs/node/pack.toml" in out
    assert files_under(target) == set()


def test_second_run_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = make_target(tmp_path)
    assert run_init(target) == 0
    capsys.readouterr()

    assert run_init(target) == 0

    out = capsys.readouterr().out
    assert "create:" not in out
    assert "overwrite:" not in out
    assert "HARNESS INIT DONE: 0 file(s) written" in out


def test_changed_kit_file_is_a_conflict_and_nothing_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    assert run_init(target) == 0
    guards = target / "scripts" / "harness" / "guards.py"
    guards.write_text("# local edit\n", encoding="utf-8")
    (target / "harness" / "core.toml").unlink()
    capsys.readouterr()

    assert run_init(target) == 1

    out = capsys.readouterr().out
    assert "conflict: scripts/harness/guards.py" in out
    assert "nothing was written" in out
    assert guards.read_text(encoding="utf-8") == "# local edit\n"
    assert not (target / "harness" / "core.toml").exists()


def test_force_overwrites_kit_files_but_keeps_project_files(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target) == 0
    guards = target / "scripts" / "harness" / "guards.py"
    guards.write_text("# local edit\n", encoding="utf-8")
    agents = target / "CLAUDE.md"
    agents.write_text("# Contrato do projeto\n", encoding="utf-8")

    assert run_init(target, "--force") == 0

    assert guards.read_bytes() == (SOURCE / "scripts" / "harness" / "guards.py").read_bytes()
    assert agents.read_text(encoding="utf-8") == "# Contrato do projeto\n"


def test_kept_harness_toml_warns_about_packs_it_does_not_enable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    (target / "harness.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")

    assert run_init(target, "--packs", "node") == 0

    out = capsys.readouterr().out
    assert "kept: harness.toml" in out
    assert 'add "node" to [packs].enabled' in out
    assert (target / "harness.toml").read_text(encoding="utf-8") == '[project]\nname = "x"\n'


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--packs", "rust"], "unsupported pack `rust`"),
        (["--packs"], "--packs needs a value"),
        (["--bogus"], "unknown argument `--bogus`"),
    ],
)
def test_invalid_arguments_fail_with_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    target = make_target(tmp_path)

    assert run_init(target, *args) == 1

    assert message in capsys.readouterr().out
    assert files_under(target) == set()


def test_missing_target_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_init(tmp_path / "missing") == 1
    assert "not an existing directory" in capsys.readouterr().out


def test_the_kit_source_is_never_a_target(capsys: pytest.CaptureFixture[str]) -> None:
    assert init.main(["--dry-run"], source=SOURCE, cwd=SOURCE) == 1
    assert "own source repository" in capsys.readouterr().out


def test_a_folder_inside_the_kit_source_is_never_a_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "kit"
    inner = source / "tests" / "sandbox"
    inner.mkdir(parents=True)

    assert init.main(["--target", str(inner), "--dry-run"], source=source, cwd=inner) == 1

    assert "own source repository" in capsys.readouterr().out


def test_global_antigravity_config_is_never_a_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    target = home / ".gemini" / "config"
    target.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)

    assert run_init(target) == 1

    assert "~/.gemini/" in capsys.readouterr().out
    assert files_under(target) == set()


def test_cli_dispatches_init(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = make_target(tmp_path)

    assert cli.main(["init", "--target", str(target), "--dry-run"]) == 0

    assert "HARNESS INIT (dry-run" in capsys.readouterr().out


def snapshot(root: Path) -> dict[str, bytes]:
    return {relative: (root / relative).read_bytes() for relative in files_under(root)}


# [init] skip_templates (Requisito 8, specs/kit-adoption-compat).
RULE_FILES = {
    "anti-patterns": ".claude/rules/anti-patterns.md",
    "product": ".claude/rules/product.md",
    "structure": ".claude/rules/structure.md",
    "tech": ".claude/rules/tech.md",
}


def report_lines(out: str) -> set[str]:
    return {line.strip() for line in out.splitlines()}


@pytest.mark.parametrize(
    ("args", "written"), [((), True), (("--dry-run",), False)], ids=["apply", "dry-run"]
)
def test_init_skips_templates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: tuple[str, ...], written: bool
) -> None:
    target = make_target(tmp_path)
    (target / "harness.toml").write_text(
        '[init]\nskip_templates = ["product", "tech"]\n', encoding="utf-8"
    )

    assert run_init(target, *args) == 0

    lines = report_lines(capsys.readouterr().out)
    assert f"skipped: {RULE_FILES['product']}" in lines
    assert f"skipped: {RULE_FILES['tech']}" in lines
    assert not (target / RULE_FILES["product"]).exists()
    assert not (target / RULE_FILES["tech"]).exists()
    assert f"create: {RULE_FILES['structure']}" in lines
    assert f"create: {RULE_FILES['anti-patterns']}" in lines
    assert (target / RULE_FILES["structure"]).is_file() is written
    assert (target / RULE_FILES["anti-patterns"]).is_file() is written


@pytest.mark.parametrize(
    "seed",
    [{"harness.toml": '[project]\nname = "x"\n'}, {"harness.toml": "[init]\n"}, {}],
    ids=["init-table-absent", "skip-key-absent", "no-harness-toml"],
)
def test_init_without_skip_templates_behaves_as_before(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], seed: dict[str, str]
) -> None:
    target = make_target(tmp_path)
    for relative, text in seed.items():
        (target / relative).write_text(text, encoding="utf-8")

    assert run_init(target) == 0

    out = capsys.readouterr().out
    lines = report_lines(out)
    assert "skipped:" not in out
    for name, relative in RULE_FILES.items():
        assert f"create: {relative}" in lines
        template = SOURCE / "harness" / "templates" / f"{name}.md"
        assert (target / relative).read_bytes() == template.read_bytes()


def test_init_fails_on_invalid_skip_templates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    (target / "harness.toml").write_text(
        '[init]\nskip_templates = ["product", "AGENTS"]\n', encoding="utf-8"
    )
    before = snapshot(target)

    assert run_init(target) == 1

    failures = [
        line
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("HARNESS INIT FAILED: [init] skip_templates")
    ]
    assert any("`AGENTS`" in line for line in failures)
    assert snapshot(target) == before


def test_init_fails_on_invalid_target_toml(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    (target / "harness.toml").write_text("[init\nskip_templates = \n", encoding="utf-8")
    before = snapshot(target)

    assert run_init(target) == 1

    out = capsys.readouterr().out
    assert any(
        line.startswith("HARNESS INIT FAILED: harness.toml is not valid TOML (")
        for line in out.splitlines()
    )
    assert snapshot(target) == before


CORE_RULE_FILES = frozenset({"security.md", "ai-security.md", "behavior.md", "testing.md"})
PROJECT_RULE_FILES = frozenset({"anti-patterns.md", "product.md", "structure.md", "tech.md"})
CORE_AGENT_FILES = frozenset(
    {
        "researcher.md",
        "planner.md",
        "implementer.md",
        "code-reviewer.md",
        "security-auditor.md",
    }
)
CORE_SKILL_DIRS = frozenset(
    {
        "spec-fast-track",
        "spec-driven",
        "review",
        "fix-bug",
        "write-tests",
        "git-worktree-flow",
    }
)


def test_init_standalone_has_no_global_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    target = make_target(tmp_path)

    assert run_init(target, "--mode", "hybrid") == 1
    assert "unknown argument `--mode`" in capsys.readouterr().out
    assert files_under(target) == set()

    assert run_init(target) == 0
    assert (target / ".claude" / "rules" / "security.md").is_file()
    assert (target / ".claude" / "agents" / "researcher.md").is_file()
    assert (target / ".claude" / "skills" / "spec-driven" / "SKILL.md").is_file()
    assert not (fake_home / ".gemini").exists()
    assert not (fake_home / ".claude").exists()


def test_init_projects_exact_core_bundle(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target) == 0

    rules_dir = target / ".claude" / "rules"
    agents_dir = target / ".claude" / "agents"
    skills_dir = target / ".claude" / "skills"
    assert {p.name for p in rules_dir.iterdir() if p.is_file()} == (
        CORE_RULE_FILES | PROJECT_RULE_FILES
    )
    assert not (rules_dir / "CLAUDE.md").exists()
    assert {p.name for p in agents_dir.iterdir() if p.is_file()} == CORE_AGENT_FILES
    assert {p.name for p in skills_dir.iterdir() if p.is_dir()} == CORE_SKILL_DIRS

    for rule in CORE_RULE_FILES:
        assert (rules_dir / rule).read_bytes() == (SOURCE / "plugin" / "rules" / rule).read_bytes()
    for agent_file in CORE_AGENT_FILES:
        assert (agents_dir / agent_file).read_bytes() == (
            SOURCE / "plugin" / "agents" / agent_file
        ).read_bytes()
    for skill in CORE_SKILL_DIRS:
        expected_files = {
            p.relative_to(SOURCE / "plugin" / "skills" / skill).as_posix()
            for p in (SOURCE / "plugin" / "skills" / skill).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
        }
        actual_files = {
            p.relative_to(skills_dir / skill).as_posix()
            for p in (skills_dir / skill).rglob("*")
            if p.is_file()
        }
        assert actual_files == expected_files
        for rel in expected_files:
            assert (skills_dir / skill / rel).read_bytes() == (
                SOURCE / "plugin" / "skills" / skill / rel
            ).read_bytes()


def test_init_preserves_adr0016_layers(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target) == 0

    assert (
        check_structure.parse_front_matter((target / "CLAUDE.md").read_text(encoding="utf-8"))
        is None
    )
    for rule in ("security.md", "ai-security.md", "behavior.md"):
        assert (
            check_structure.parse_front_matter(
                (target / ".claude" / "rules" / rule).read_text(encoding="utf-8")
            )
            is None
        )

    testing_meta = check_structure.parse_front_matter(
        (target / ".claude" / "rules" / "testing.md").read_text(encoding="utf-8")
    )
    assert testing_meta is not None
    assert isinstance(testing_meta.get("paths"), list) and testing_meta["paths"]

    for skill in CORE_SKILL_DIRS:
        skill_meta = check_structure.parse_front_matter(
            (target / ".claude" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
        )
        assert skill_meta is not None
        assert skill_meta.get("name") == skill

    for agent_file in CORE_AGENT_FILES:
        agent_meta = check_structure.parse_front_matter(
            (target / ".claude" / "agents" / agent_file).read_text(encoding="utf-8")
        )
        assert agent_meta is not None
        assert agent_meta.get("model") in {"haiku", "sonnet", "inherit"}
        assert agent_meta.get("tools")
        assert "subagent" not in agent_meta
        assert "mainAgent" not in agent_meta


def test_init_force_overwrites_kit_owned_and_keeps_project_owned(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "bi-pbip") == 0

    kit_owned_paths = (
        ".claude/rules/security.md",
        ".claude/agents/researcher.md",
        ".claude/skills/spec-driven/SKILL.md",
        ".claude/skills/powerbi-pbip-tmdl/SKILL.md",
        ".claude/agents/powerbi-architect.md",
    )
    for rel in kit_owned_paths:
        (target / rel).write_text("# local override\n", encoding="utf-8")

    project_edits = {
        "CLAUDE.md": "# Contrato local\n",
        "harness.toml": '[project]\nname = "custom"\n',
        ".claude/rules/product.md": "---\ntrigger: always_on\n---\n# Produto local\n",
        ".claude/rules/tech.md": "---\ntrigger: always_on\n---\n# Tech local\n",
        ".claude/rules/structure.md": "---\ntrigger: always_on\n---\n# Estrutura local\n",
        ".claude/rules/anti-patterns.md": "---\ntrigger: always_on\n---\n# Erros locais\n",
    }
    for rel, content in project_edits.items():
        (target / rel).write_text(content, encoding="utf-8")

    assert run_init(target, "--packs", "bi-pbip") == 1
    assert run_init(target, "--packs", "bi-pbip", "--force") == 0

    expected_sources = {
        ".claude/rules/security.md": SOURCE / "plugin" / "rules" / "security.md",
        ".claude/agents/researcher.md": SOURCE / "plugin" / "agents" / "researcher.md",
        ".claude/skills/spec-driven/SKILL.md": (
            SOURCE / "plugin" / "skills" / "spec-driven" / "SKILL.md"
        ),
        ".claude/skills/powerbi-pbip-tmdl/SKILL.md": (
            SOURCE / "plugin" / "skills" / "powerbi-pbip-tmdl" / "SKILL.md"
        ),
        ".claude/agents/powerbi-architect.md": (
            SOURCE / "plugin" / "agents" / "powerbi-architect.md"
        ),
    }
    for rel, src_path in expected_sources.items():
        assert (target / rel).read_bytes() == src_path.read_bytes()

    for rel, content in project_edits.items():
        assert (target / rel).read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    ("packs", "shared_skill", "expected_agents"),
    [
        (
            ("bi-pbip", "web-ui"),
            "dataviz-accessibility-darkmode",
            ("powerbi-architect.md",),
        ),
        (
            ("ai-engineering", "chatbot-agents"),
            "mcp-governance",
            ("claude-architect.md",),
        ),
    ],
    ids=["bi-pbip+web-ui", "ai-engineering+chatbot-agents"],
)
def test_init_deduplicates_shared_pack_skills(
    tmp_path: Path,
    packs: tuple[str, ...],
    shared_skill: str,
    expected_agents: tuple[str, ...],
) -> None:
    target = make_target(tmp_path)

    actions = init.plan(SOURCE, init.Options(target=target, packs=packs))
    paths = [action.path for action in actions]
    shared_path = f".claude/skills/{shared_skill}/SKILL.md"
    assert len(paths) == len(set(paths))
    assert paths.count(shared_path) == 1

    assert run_init(target, "--packs", ",".join(packs)) == 0
    assert (target / shared_path).read_bytes() == (
        SOURCE / "plugin" / "skills" / shared_skill / "SKILL.md"
    ).read_bytes()
    for agent_name in expected_agents:
        assert (target / ".claude" / "agents" / agent_name).read_bytes() == (
            SOURCE / "plugin" / "agents" / agent_name
        ).read_bytes()


def test_init_rejects_symlink_escape_in_plugin_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    shutil.copytree(SOURCE / "scripts" / "harness", source / "scripts" / "harness")
    shutil.copytree(SOURCE / "harness", source / "harness")
    shutil.copytree(SOURCE / "plugin", source / "plugin")
    (source / "docs" / "adr").mkdir(parents=True)
    shutil.copy2(SOURCE / init.ADR_TEMPLATE, source / init.ADR_TEMPLATE)

    escape_file = source / "plugin" / "skills" / "spec-fast-track" / "escape.md"
    escape_file.write_text("# escaped\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret\n", encoding="utf-8")

    orig_is_symlink = Path.is_symlink
    orig_islink = os.path.islink
    orig_resolve = Path.resolve

    def fake_is_symlink(self: Path) -> bool:
        return self == escape_file or orig_is_symlink(self)

    def fake_islink(path: str | os.PathLike[str]) -> bool:
        return Path(path) == escape_file or orig_islink(path)

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        return outside if self == escape_file else orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    monkeypatch.setattr(os.path, "islink", fake_islink)
    monkeypatch.setattr(Path, "resolve", fake_resolve)

    target = make_target(tmp_path)
    with pytest.raises(init.InitError, match=r"(?i)symlink|outside|escape"):
        init.plan(source, init.Options(target=target))
    assert files_under(target) == set()


def test_init_projects_six_core_skills_and_catalog_toml(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert init.CORE_SKILLS == (
        "spec-fast-track",
        "spec-driven",
        "review",
        "fix-bug",
        "write-tests",
        "git-worktree-flow",
    )
    assert run_init(target) == 0
    assert (target / "harness" / "catalog.toml").read_bytes() == (
        SOURCE / "harness" / "catalog.toml"
    ).read_bytes()
    for optional_skill in ("verify-app", "harness-setup", "repo-map", "pr-impact-analysis"):
        assert not (target / ".claude" / "skills" / optional_skill).exists()


def test_init_catalog_and_recommend_modes_print_output_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert init.main(["--catalog"], source=SOURCE, cwd=tmp_path) == 0
    catalog_out = capsys.readouterr().out
    for expected in ("essential", "standard", "platform", "spec-driven"):
        assert expected in catalog_out
    assert files_under(tmp_path) == set()

    assert init.main(["--catalog", "--json"], source=SOURCE, cwd=tmp_path) == 0
    catalog_json = json.loads(capsys.readouterr().out)
    assert {"profiles", "packs", "skills"} <= set(catalog_json)
    assert files_under(tmp_path) == set()

    target = make_target(tmp_path)
    (target / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")

    assert (
        init.main(["--recommend", "--target", str(target), "--json"], source=SOURCE, cwd=tmp_path)
        == 0
    )
    rec_json = json.loads(capsys.readouterr().out)
    assert {"profile", "packs", "skills", "suggested_command"} <= set(rec_json)
    assert "python" in rec_json["packs"]
    assert files_under(target) == {"pyproject.toml"}

    assert init.main(["--catalog", "--force"], source=SOURCE, cwd=tmp_path) == 1
    assert "HARNESS INIT FAILED" in capsys.readouterr().out

    assert (
        init.main(
            ["--recommend", "--target", str(target), "--sync-config"], source=SOURCE, cwd=tmp_path
        )
        == 1
    )
    assert "HARNESS INIT FAILED" in capsys.readouterr().out


def test_init_profile_two_and_three_project_profile_skills_and_write_config(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path, "app-p2")
    assert run_init(target, "--profile", "2") == 0

    for skill in (*CORE_SKILL_DIRS, "repo-map", "pr-impact-analysis"):
        assert (target / ".claude" / "skills" / skill / "SKILL.md").is_file()
    assert not (target / ".claude" / "skills" / "create-specialist").exists()
    assert config.load(target / "harness.toml").profile == 2
    assert "profile = 2" in (target / "harness.toml").read_text(encoding="utf-8")
    assert check_tamper.verify(target) == []
    assert doctor.main([], root=target) == 0

    target = make_target(tmp_path, "app-p3")
    assert run_init(target, "--profile", "3") == 0

    for skill in (*CORE_SKILL_DIRS, "repo-map", "pr-impact-analysis", "create-specialist"):
        assert (target / ".claude" / "skills" / skill / "SKILL.md").is_file()
    assert config.load(target / "harness.toml").profile == 3
    assert "profile = 3" in (target / "harness.toml").read_text(encoding="utf-8")


def test_init_skills_resolves_transitive_requires_skills_and_exclude_skills(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path, "app-transitive")
    assert run_init(target, "--skills", "schema-drift-gatekeeper") == 0

    assert (target / ".claude" / "skills" / "schema-drift-gatekeeper" / "SKILL.md").is_file()
    assert (target / ".claude" / "skills" / "data-contracts-odcs" / "SKILL.md").is_file()
    assert config.load(target / "harness.toml").skills == ("schema-drift-gatekeeper",)
    assert check_tamper.verify(target) == []

    target = make_target(tmp_path, "app-exclude")
    assert (
        run_init(
            target,
            "--profile",
            "2",
            "--skills",
            "verify-app",
            "--exclude-skills",
            "pr-impact-analysis",
        )
        == 0
    )

    assert (target / ".claude" / "skills" / "repo-map" / "SKILL.md").is_file()
    assert (target / ".claude" / "skills" / "verify-app" / "SKILL.md").is_file()
    assert not (target / ".claude" / "skills" / "pr-impact-analysis").exists()
    assert check_tamper.verify(target) == []


@pytest.mark.parametrize(
    "args",
    [
        ("--profile", "4"),
        ("--skills", "unknown-skill"),
        ("--skills", "harness-setup"),
        ("--exclude-skills", "spec-driven"),
        ("--skills", "schema-drift-gatekeeper", "--exclude-skills", "data-contracts-odcs"),
    ],
    ids=[
        "invalid-profile",
        "unknown-skill",
        "meta-skill",
        "exclude-core-skill",
        "exclude-required-skill",
    ],
)
def test_init_rejects_invalid_profile_unknown_meta_or_protected_exclusions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    target = make_target(tmp_path)

    assert run_init(target, *args) == 1
    assert "HARNESS INIT FAILED:" in capsys.readouterr().out
    assert files_under(target) == set()


def test_init_upgrade_preserves_existing_harness_toml_selection_when_flags_omitted(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--profile", "2", "--packs", "python", "--skills", "verify-app") == 0

    verify_skill = target / ".claude" / "skills" / "verify-app" / "SKILL.md"
    verify_skill.write_text("# local edit\n", encoding="utf-8")

    assert run_init(target, "--force") == 0

    assert (target / "harness" / "packs" / "python" / "pack.toml").is_file()
    for skill in ("repo-map", "pr-impact-analysis", "verify-app"):
        assert (target / ".claude" / "skills" / skill / "SKILL.md").is_file()
    assert (
        verify_skill.read_bytes()
        == (SOURCE / "plugin" / "skills" / "verify-app" / "SKILL.md").read_bytes()
    )
    cfg = config.load(target / "harness.toml")
    assert cfg.profile == 2
    assert cfg.packs == ("python",)
    assert cfg.skills == ("verify-app",)
    assert check_tamper.verify(target) == []


def test_init_sync_config_patches_existing_harness_toml_preserving_comments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "python") == 0

    harness_toml = target / "harness.toml"
    custom_block = (
        "\n# comentario-do-projeto\n"
        "[[gates]]\n"
        'name = "custom-check"\n'
        'command = ["python", "-V"]\n'
        'hint = "Install Python"\n'
        'group = "stack"\n'
    )
    before_text = harness_toml.read_text(encoding="utf-8") + custom_block
    harness_toml.write_text(before_text, encoding="utf-8")
    capsys.readouterr()

    assert (
        run_init(
            target,
            "--profile",
            "2",
            "--packs",
            "python,node",
            "--skills",
            "verify-app",
            "--force",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "kept: harness.toml" in out
    assert "WARNING: harness.toml was kept" in out
    assert harness_toml.read_text(encoding="utf-8") == before_text

    assert (
        run_init(
            target,
            "--profile",
            "2",
            "--packs",
            "python,node",
            "--skills",
            "verify-app",
            "--sync-config",
            "--force",
        )
        == 0
    )
    synced_text = harness_toml.read_text(encoding="utf-8")
    assert "# comentario-do-projeto" in synced_text
    assert 'name = "custom-check"' in synced_text
    cfg = config.load(harness_toml)
    assert cfg.profile == 2
    assert cfg.packs == ("python", "node")
    assert cfg.skills == ("verify-app",)
    assert any(g.name == "custom-check" for g in cfg.gates)


def test_harness_toml_template_declares_determinism_section_with_lf() -> None:
    import tomllib

    raw = (SOURCE / "harness" / "templates" / "harness.toml").read_bytes()
    assert b"\r\n" not in raw
    data = tomllib.loads(raw.decode("utf-8"))
    assert data["determinism"] == {"include": [], "exempt_paths": []}
