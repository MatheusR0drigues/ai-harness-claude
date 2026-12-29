"""Tests for the local kit installer (scripts/harness/init.py, `cli.py init`)."""

import json
import os
import re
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
OMITTED_RUNTIME = frozenset({"init.py", "catalog.py"})
KIT_SCRIPTS = sorted(
    p.name for p in (SOURCE / "scripts" / "harness").glob("*.py") if p.name not in OMITTED_RUNTIME
)
PROJECT_OWNED = (
    "CLAUDE.md",
    ".harness/config.toml",
    ".claude/rules/project/anti-patterns.md",
    ".claude/rules/project/product.md",
    ".claude/rules/project/structure.md",
    ".claude/rules/project/tech.md",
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
        copied = target / ".harness" / "runtime" / name
        assert copied.read_bytes() == (SOURCE / "scripts" / "harness" / name).read_bytes()
    for omitted in sorted(OMITTED_RUNTIME):
        assert not (target / ".harness" / "runtime" / omitted).exists()
    core_text = (target / ".harness" / "core.toml").read_text(encoding="utf-8")
    assert ".harness/runtime/" in core_text
    assert "scripts/harness/" not in core_text
    assert (target / ".claude" / "settings.json").read_bytes() == init.render_hooks(SOURCE, ())
    for relative in PROJECT_OWNED:
        assert (target / relative).is_file(), relative
    assert not (target / ".harness" / "packs").exists()
    assert not (target / "scripts").exists()
    assert not (target / "harness").exists()
    assert not (target / "harness.toml").exists()


def test_init_projects_exactly_the_kit_and_no_repository_history(tmp_path: Path) -> None:
    """Requisito 1.3: ADRs 0001+, research and local [untrusted] exemptions stay in ai-harness."""
    target = make_target(tmp_path)

    assert run_init(target) == 0

    expected = {f".harness/runtime/{name}" for name in KIT_SCRIPTS}
    expected |= {
        ".harness/core.toml",
        ".harness/baseline.json",
        ".harness/catalog.toml",
        ".claude/settings.json",
        *PROJECT_OWNED,
    }
    if (SOURCE / "harness" / "mcp-catalog.toml").is_file():
        expected.add(".harness/mcp-catalog.toml")
    expected |= {f".claude/rules/core/{name}" for name in CORE_RULE_FILES}
    expected |= {f".claude/agents/{name}" for name in CORE_AGENT_FILES}
    expected |= {
        f".claude/skills/{skill}/{p.relative_to(SOURCE / 'plugin' / 'skills' / skill).as_posix()}"
        for skill in CORE_SKILL_DIRS
        for p in (SOURCE / "plugin" / "skills" / skill).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
    }
    assert files_under(target) == expected
    cfg = config.load(target / ".harness" / "config.toml")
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
    assert ".harness/lock.toml" not in written
    assert ".github/workflows/propagate.yml" not in written
    assert not any(path.startswith(".github/") for path in written)
    assert not any(part in path for path in written for part in (".agents", ".kiro", ".codex"))


def test_rendered_harness_toml_names_the_project_and_enables_the_packs(tmp_path: Path) -> None:
    target = make_target(tmp_path, "meu-servico")

    assert run_init(target, "--packs", "python,web-ui") == 0

    cfg = config.load(target / ".harness" / "config.toml")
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

    assert (target / ".harness" / "packs" / "python" / "pack.toml").is_file()
    assert not (target / ".harness" / "packs" / "python" / "rules").exists()
    assert (target / ".claude" / "rules" / "packs" / "python.md").is_file()
    assert not (target / ".harness" / "packs" / "node").exists()
    assert not (target / ".harness" / "packs" / "research-guard").exists()
    assert not (target / "harness").exists()
    assert not any(p.suffix == ".pyc" for p in (target / ".harness").rglob("*"))


def test_pack_hooks_are_registered_without_double_quotes(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "research-guard") == 0
    data = json.loads((target / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = data["hooks"]["PreToolUse"]
    commands = [h["command"] for item in entries for h in item["hooks"]]
    pack_cmd = next(c for c in commands if "research_guard.py" in c)
    expected = (
        'python "${CLAUDE_PROJECT_DIR}/.harness/packs/research-guard/scripts/research_guard.py"'
    )
    assert pack_cmd == expected
    rel_script = pack_cmd.split()[1].strip('"').removeprefix("${CLAUDE_PROJECT_DIR}/")
    assert (target / rel_script).resolve().is_file()
    links = (target / "docs" / "links.txt").read_text(encoding="utf-8")
    assert all(line.startswith("#") for line in links.splitlines() if line.strip())
    assert "hooks" in data


def test_terraform_pack_init_projects_rule_and_hook(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "terraform") == 0

    assert (target / ".harness" / "packs" / "terraform" / "pack.toml").is_file()
    assert not (target / ".harness" / "packs" / "terraform" / "rules").exists()
    assert (target / ".claude" / "rules" / "packs" / "terraform.md").is_file()
    data = json.loads((target / ".claude" / "settings.json").read_text(encoding="utf-8"))
    pre_entries = data["hooks"]["PreToolUse"]
    command = next(
        h["command"]
        for item in pre_entries
        for h in item["hooks"]
        if "terraform_guard.py" in h["command"]
    )
    expected = 'python "${CLAUDE_PROJECT_DIR}/.harness/packs/terraform/scripts/terraform_guard.py"'
    assert command == expected
    rel_script = command.split()[1].strip('"').removeprefix("${CLAUDE_PROJECT_DIR}/")
    assert (target / rel_script).resolve().is_file()
    assert check_structure.check_all(target) == []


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
        [sys.executable, str(target / ".harness" / "runtime" / "verify.py"), "--group", "core"],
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
    assert "create: .harness/runtime/cli.py" in out
    assert "create: .harness/packs/node/pack.toml" in out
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
    guards = target / ".harness" / "runtime" / "guards.py"
    guards.write_text("# local edit\n", encoding="utf-8")
    (target / ".harness" / "core.toml").unlink()
    capsys.readouterr()

    assert run_init(target) == 1

    out = capsys.readouterr().out
    assert "conflict: .harness/runtime/guards.py" in out
    assert "nothing was written" in out
    assert guards.read_text(encoding="utf-8") == "# local edit\n"
    assert not (target / ".harness" / "core.toml").exists()


def test_force_overwrites_kit_files_but_keeps_project_files(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    assert run_init(target) == 0
    guards = target / ".harness" / "runtime" / "guards.py"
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
    (target / ".harness").mkdir()
    (target / ".harness" / "config.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")

    assert run_init(target, "--packs", "node") == 0

    out = capsys.readouterr().out
    assert "kept: .harness/config.toml" in out
    assert 'add "node" to [packs].enabled' in out
    assert (target / ".harness" / "config.toml").read_text(
        encoding="utf-8"
    ) == '[project]\nname = "x"\n'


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
    "anti-patterns": ".claude/rules/project/anti-patterns.md",
    "product": ".claude/rules/project/product.md",
    "structure": ".claude/rules/project/structure.md",
    "tech": ".claude/rules/project/tech.md",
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
    (target / ".harness").mkdir()
    (target / ".harness" / "config.toml").write_text(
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
    [
        {".harness/config.toml": '[project]\nname = "x"\n'},
        {".harness/config.toml": "[init]\n"},
        {},
    ],
    ids=["init-table-absent", "skip-key-absent", "no-config-toml"],
)
def test_init_without_skip_templates_behaves_as_before(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], seed: dict[str, str]
) -> None:
    target = make_target(tmp_path)
    for relative, text in seed.items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    assert run_init(target) == 0

    out = capsys.readouterr().out
    lines = report_lines(out)
    assert "skipped:" not in out
    for name, relative in RULE_FILES.items():
        assert f"create: {relative}" in lines
        template = SOURCE / "harness" / "templates" / f"{name}.md"
        # Calls the internal renderer specified for consumer projection; no public seam exists.
        expected = init._render_project_template(  # pyright: ignore[reportPrivateUsage]
            template.read_bytes()
        )
        assert (target / relative).read_bytes() == expected


def test_init_fails_on_invalid_skip_templates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    (target / ".harness").mkdir()
    (target / ".harness" / "config.toml").write_text(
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
    (target / ".harness").mkdir()
    (target / ".harness" / "config.toml").write_text("[init\nskip_templates = \n", encoding="utf-8")
    before = snapshot(target)

    assert run_init(target) == 1

    out = capsys.readouterr().out
    assert any(
        line.startswith("HARNESS INIT FAILED: .harness/config.toml is not valid TOML (")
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
    assert (target / ".claude" / "rules" / "core" / "security.md").is_file()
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
    assert {p.name for p in (rules_dir / "core").iterdir() if p.is_file()} == CORE_RULE_FILES
    assert {p.name for p in (rules_dir / "project").iterdir() if p.is_file()} == (
        PROJECT_RULE_FILES
    )
    assert not (rules_dir / "CLAUDE.md").exists()
    assert not (rules_dir / "core" / "CLAUDE.md").exists()
    assert {p.name for p in agents_dir.iterdir() if p.is_file()} == CORE_AGENT_FILES
    assert {p.name for p in skills_dir.iterdir() if p.is_dir()} == CORE_SKILL_DIRS

    for rule in CORE_RULE_FILES:
        assert (rules_dir / "core" / rule).read_bytes() == init._rewrite_consumer_markdown(  # pyright: ignore[reportPrivateUsage]
            (SOURCE / "plugin" / "rules" / rule).read_bytes(),
            f".claude/rules/core/{rule}",
        )
    for agent_file in CORE_AGENT_FILES:
        assert (agents_dir / agent_file).read_bytes() == init._rewrite_consumer_markdown(  # pyright: ignore[reportPrivateUsage]
            (SOURCE / "plugin" / "agents" / agent_file).read_bytes(),
            f".claude/agents/{agent_file}",
        )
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
            raw = (SOURCE / "plugin" / "skills" / skill / rel).read_bytes()
            dest = f".claude/skills/{skill}/{rel}"
            expected = (
                init._rewrite_consumer_markdown(raw, dest)  # pyright: ignore[reportPrivateUsage]
                if rel.endswith(".md")
                else raw
            )
            assert (skills_dir / skill / rel).read_bytes() == expected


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
                (target / ".claude" / "rules" / "core" / rule).read_text(encoding="utf-8")
            )
            is None
        )

    testing_text = (target / ".claude" / "rules" / "core" / "testing.md").read_text(
        encoding="utf-8"
    )
    testing_meta = check_structure.parse_front_matter(testing_text)
    assert testing_meta is not None
    assert "paths" in testing_meta
    assert [ln.strip()[2:].strip() for ln in testing_text.splitlines() if ln.startswith("  - ")]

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
        ".claude/rules/core/security.md",
        ".claude/agents/researcher.md",
        ".claude/skills/spec-driven/SKILL.md",
        ".claude/skills/powerbi-pbip-tmdl/SKILL.md",
    )
    for rel in kit_owned_paths:
        (target / rel).write_text("# local override\n", encoding="utf-8")

    project_edits = {
        "CLAUDE.md": "# Contrato local\n",
        ".harness/config.toml": '[project]\nname = "custom"\n',
        ".claude/rules/project/product.md": "# Produto local\n",
        ".claude/rules/project/tech.md": "# Tech local\n",
        ".claude/rules/project/structure.md": "# Estrutura local\n",
        ".claude/rules/project/anti-patterns.md": (
            "---\npaths:\n  - .claude/rules/project/anti-patterns.md\n---\n# Erros locais\n"
        ),
    }
    for rel, content in project_edits.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    assert run_init(target, "--packs", "bi-pbip") == 1
    assert run_init(target, "--packs", "bi-pbip", "--force") == 0

    expected_sources = {
        ".claude/rules/core/security.md": SOURCE / "plugin" / "rules" / "security.md",
        ".claude/agents/researcher.md": SOURCE / "plugin" / "agents" / "researcher.md",
        ".claude/skills/spec-driven/SKILL.md": (
            SOURCE / "plugin" / "skills" / "spec-driven" / "SKILL.md"
        ),
        ".claude/skills/powerbi-pbip-tmdl/SKILL.md": (
            SOURCE / "plugin" / "skills" / "powerbi-pbip-tmdl" / "SKILL.md"
        ),
    }
    for rel, src_path in expected_sources.items():
        assert (target / rel).read_bytes() == init._rewrite_consumer_markdown(  # pyright: ignore[reportPrivateUsage]
            src_path.read_bytes(), rel
        )

    for rel, content in project_edits.items():
        assert (target / rel).read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    ("packs", "shared_skill", "expected_agents"),
    [
        (
            ("bi-pbip", "web-ui"),
            "dataviz-accessibility-darkmode",
            (),
        ),
        (
            ("ai-engineering", "chatbot-agents"),
            "mcp-governance",
            (),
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
    assert (target / shared_path).read_bytes() == init._rewrite_consumer_markdown(  # pyright: ignore[reportPrivateUsage]
        (SOURCE / "plugin" / "skills" / shared_skill / "SKILL.md").read_bytes(),
        shared_path,
    )
    assert expected_agents == ()
    assert {p.name for p in (target / ".claude" / "agents").iterdir() if p.is_file()} == (
        CORE_AGENT_FILES
    )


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
    assert (target / ".harness" / "catalog.toml").read_bytes() == (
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
    assert config.load(target / ".harness" / "config.toml").profile == 2
    assert "profile = 2" in (target / ".harness" / "config.toml").read_text(encoding="utf-8")
    assert check_tamper.verify(target) == []
    assert doctor.main([], root=target) == 0

    target = make_target(tmp_path, "app-p3")
    assert run_init(target, "--profile", "3") == 0

    for skill in (*CORE_SKILL_DIRS, "repo-map", "pr-impact-analysis", "create-specialist"):
        assert (target / ".claude" / "skills" / skill / "SKILL.md").is_file()
    assert config.load(target / ".harness" / "config.toml").profile == 3
    assert "profile = 3" in (target / ".harness" / "config.toml").read_text(encoding="utf-8")


def test_init_skills_resolves_transitive_requires_skills_and_exclude_skills(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path, "app-transitive")
    assert run_init(target, "--skills", "schema-drift-gatekeeper") == 0

    assert (target / ".claude" / "skills" / "schema-drift-gatekeeper" / "SKILL.md").is_file()
    assert (target / ".claude" / "skills" / "data-contracts-odcs" / "SKILL.md").is_file()
    assert config.load(target / ".harness" / "config.toml").skills == ("schema-drift-gatekeeper",)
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

    assert (target / ".harness" / "packs" / "python" / "pack.toml").is_file()
    for skill in ("repo-map", "pr-impact-analysis", "verify-app"):
        assert (target / ".claude" / "skills" / skill / "SKILL.md").is_file()
    assert verify_skill.read_bytes() == init._rewrite_consumer_markdown(  # pyright: ignore[reportPrivateUsage]
        (SOURCE / "plugin" / "skills" / "verify-app" / "SKILL.md").read_bytes(),
        ".claude/skills/verify-app/SKILL.md",
    )
    cfg = config.load(target / ".harness" / "config.toml")
    assert cfg.profile == 2
    assert cfg.packs == ("python",)
    assert cfg.skills == ("verify-app",)
    assert check_tamper.verify(target) == []


def test_init_sync_config_patches_existing_harness_toml_preserving_comments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    assert run_init(target, "--packs", "python") == 0

    harness_toml = target / ".harness" / "config.toml"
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
    assert "kept: .harness/config.toml" in out
    assert "WARNING: .harness/config.toml was kept" in out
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


def test_init_dotdir_creates_harness_motor_artifacts(tmp_path: Path) -> None:
    target = make_target(tmp_path, "motor-dotdir")

    assert run_init(target, "--packs", "python") == 0

    assert (target / ".harness" / "config.toml").is_file()
    assert (target / ".harness" / "core.toml").is_file()
    assert (target / ".harness" / "baseline.json").is_file()
    assert (target / ".harness" / "catalog.toml").is_file()
    assert (target / ".harness" / "runtime" / "cli.py").is_file()
    assert (target / ".harness" / "runtime" / "verify.py").is_file()
    assert (target / ".harness" / "packs" / "python" / "pack.toml").is_file()
    assert check_tamper.verify(target) == []


def test_init_dotdir_projects_catalog_toml(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target) == 0

    assert (target / ".harness" / "catalog.toml").read_bytes() == (
        SOURCE / "harness" / "catalog.toml"
    ).read_bytes()
    assert not (target / "harness" / "catalog.toml").exists()


def test_init_dotdir_omits_init_and_catalog_from_runtime(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target) == 0

    runtime_dir = target / ".harness" / "runtime"
    assert not (runtime_dir / "init.py").exists()
    assert not (runtime_dir / "catalog.py").exists()
    assert (runtime_dir / "verify.py").is_file()


def test_init_dotdir_pack_omits_rules_dir_and_rewrites_pack_toml(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    source_pack_bytes = (SOURCE / "harness" / "packs" / "research-guard" / "pack.toml").read_bytes()

    assert run_init(target, "--packs", "python,research-guard") == 0

    assert not (target / ".harness" / "packs" / "python" / "rules").exists()
    assert not (target / ".harness" / "packs" / "research-guard" / "rules").exists()
    assert (target / ".claude" / "rules" / "packs" / "python.md").is_file()
    assert (target / ".claude" / "rules" / "packs" / "research-policy.md").is_file()
    assert (
        target / ".harness" / "packs" / "research-guard" / "scripts" / "research_guard.py"
    ).is_file()
    py_pack = (target / ".harness" / "packs" / "python" / "pack.toml").read_text(encoding="utf-8")
    rg_pack = (target / ".harness" / "packs" / "research-guard" / "pack.toml").read_text(
        encoding="utf-8"
    )
    assert ".harness/packs/python/scripts/" in py_pack
    assert not re.search(r"(?<![.\w/])harness/packs/python/scripts/", py_pack)
    assert ".harness/packs/research-guard/scripts/research_guard.py" in rg_pack
    assert not re.search(r"(?<![.\w/])harness/packs/research-guard/", rg_pack)
    assert (
        SOURCE / "harness" / "packs" / "research-guard" / "pack.toml"
    ).read_bytes() == source_pack_bytes


def test_init_dotdir_creates_zero_root_scripts_or_harness_dirs(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "python,terraform") == 0

    assert not (target / "scripts").exists()
    assert not (target / "harness").exists()
    assert not (target / "harness.toml").exists()


@pytest.mark.parametrize(
    ("profile_args", "expect_adr"),
    [
        (("--profile", "1"), False),
        (("--profile", "2"), True),
        (("--profile", "3"), True),
        ((), True),
    ],
    ids=["profile-1", "profile-2", "profile-3", "profile-default"],
)
def test_init_dotdir_adr_template_by_profile(
    tmp_path: Path, profile_args: tuple[str, ...], expect_adr: bool
) -> None:
    target = make_target(tmp_path)

    assert run_init(target, *profile_args) == 0

    assert (target / "docs" / "adr" / "0000-template.md").is_file() is expect_adr
    assert check_structure.check_all(target) == []


def test_init_dotdir_profile_1_preserves_existing_adr_template(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    adr_path = target / "docs" / "adr" / "0000-template.md"
    adr_path.parent.mkdir(parents=True)
    adr_path.write_text("# Custom ADR\n", encoding="utf-8")

    assert run_init(target, "--profile", "1") == 0

    assert adr_path.read_text(encoding="utf-8") == "# Custom ADR\n"


def test_init_rewrites_core_toml_commands_to_dotdir_runtime() -> None:
    import tomllib

    raw = (SOURCE / "harness" / "core.toml").read_bytes()
    # Calls the internal helper specified in design.md; no public seam exists.
    rewritten = init._rewrite_core_toml(raw)  # pyright: ignore[reportPrivateUsage]
    text = rewritten.decode("utf-8")

    assert "scripts/harness/" not in text
    assert ".harness/runtime/" in text
    parsed = config.parse(tomllib.loads(text))
    assert all(
        gate.command[1].startswith(".harness/runtime/")
        for gate in parsed.gates
        if len(gate.command) > 1 and gate.command[0] == "python"
    )

    with pytest.raises(init.InitError):
        # Calls the internal helper specified in design.md; no public seam exists.
        init._rewrite_core_toml(b"[[gates]\nbroken = true\n")  # pyright: ignore[reportPrivateUsage]


def test_init_rewrites_pack_toml_commands_without_mutating_source() -> None:
    import tomllib

    pack_path = SOURCE / "harness" / "packs" / "api-contracts" / "pack.toml"
    before = pack_path.read_bytes()
    # Calls the internal helper specified in design.md; no public seam exists.
    rewritten = init._rewrite_pack_toml(before, "api-contracts")  # pyright: ignore[reportPrivateUsage]
    text = rewritten.decode("utf-8")

    assert not re.search(r"(?<![.\w/])harness/packs/api-contracts/", text)
    assert ".harness/packs/api-contracts/" in text
    assert isinstance(tomllib.loads(text), dict)
    assert pack_path.read_bytes() == before

    with pytest.raises(init.InitError):
        # Calls the internal helper specified in design.md; no public seam exists.
        init._rewrite_pack_toml(b"[pack\nbroken = 1\n", "python")  # pyright: ignore[reportPrivateUsage]


def _seed_legacy_consumer(target: Path, *, harness_toml_text: str | None = None) -> None:
    (target / "scripts" / "harness").mkdir(parents=True)
    for py_file in (SOURCE / "scripts" / "harness").glob("*.py"):
        (target / "scripts" / "harness" / py_file.name).write_bytes(py_file.read_bytes())
    (target / "harness").mkdir(parents=True)
    (target / "harness" / "core.toml").write_bytes((SOURCE / "harness" / "core.toml").read_bytes())
    (target / "harness" / "baseline.json").write_text(
        '{"version": 2, "files": {}}\n', encoding="utf-8"
    )
    (target / "harness" / "catalog.toml").write_bytes(
        (SOURCE / "harness" / "catalog.toml").read_bytes()
    )
    shutil.copytree(
        SOURCE / "harness" / "packs" / "research-guard",
        target / "harness" / "packs" / "research-guard",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    cfg_text = (
        harness_toml_text
        if harness_toml_text is not None
        else '[project]\nname = "legado"\n\n[packs]\nenabled = ["research-guard"]\n'
    )
    (target / "harness.toml").write_bytes(cfg_text.encode("utf-8"))
    (target / "tools").mkdir(parents=True, exist_ok=True)
    (target / "tools" / "meu_hook.py").write_text("import sys\n\nsys.exit(0)\n", encoding="utf-8")
    hooks_tpl = json.loads(
        (SOURCE / "harness" / "templates" / "settings.claude.json").read_text("utf-8")
    )
    rg_cmd = "python harness/packs/research-guard/scripts/research_guard.py"
    pre_list = list(hooks_tpl["hooks"]["PreToolUse"])
    pre_list.append(
        {
            "matcher": "",
            "hooks": [{"type": "command", "command": rg_cmd, "timeout": 30}],
        }
    )
    pre_list.append(
        {
            "matcher": "",
            "hooks": [{"type": "command", "command": "python tools/meu_hook.py", "timeout": 10}],
        }
    )
    hooks_tpl["hooks"]["PreToolUse"] = pre_list
    settings_path = target / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_bytes((json.dumps(hooks_tpl, indent=2) + "\n").encode("utf-8"))


def test_init_detects_legacy_layout_and_plans_migration(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(target)

    actions = init.plan(SOURCE, init.Options(target=target, packs=("research-guard",), force=True))
    by_path = {action.path: action.status for action in actions}

    assert by_path[".harness/config.toml"] == "migrate"
    assert by_path["harness.toml"] == "remove"
    assert by_path["harness/core.toml"] == "remove"
    assert by_path["harness/baseline.json"] == "remove"
    assert by_path["harness/catalog.toml"] == "remove"
    assert by_path["scripts/harness/cli.py"] == "remove"
    assert by_path["scripts/harness/init.py"] == "remove"
    assert by_path["harness/packs/research-guard/pack.toml"] == "remove"
    assert by_path["harness/packs/research-guard/rules/research-policy.md"] == "remove"
    assert by_path[".claude/settings.json"] == "merge"


def test_init_migrates_harness_toml_byte_for_byte_with_comments(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    legacy_text = (
        "# comentario importante do cliente\r\n"
        "[project]\r\n"
        'name = "legado"\r\n'
        "profile = 2\r\n\r\n"
        "[packs]\r\n"
        'enabled = ["research-guard"]\r\n'
    )
    _seed_legacy_consumer(target, harness_toml_text=legacy_text)
    expected_bytes = legacy_text.encode("utf-8")

    assert run_init(target, "--force") == 0

    assert (target / ".harness" / "config.toml").read_bytes() == expected_bytes
    assert not (target / "harness.toml").exists()
    assert config.load(target / ".harness" / "config.toml").profile == 2


def test_init_never_overwrites_existing_dotdir_config_even_with_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(target, harness_toml_text='[project]\nname = "antigo"\n')
    (target / ".harness").mkdir()
    existing_bytes = b'# ja migrado\n[project]\nname = "novo"\n'
    (target / ".harness" / "config.toml").write_bytes(existing_bytes)
    capsys.readouterr()

    assert run_init(target, "--force") == 0

    out = capsys.readouterr().out
    assert "kept: .harness/config.toml" in out
    assert (target / ".harness" / "config.toml").read_bytes() == existing_bytes


def test_init_migration_preserves_third_party_hooks_and_upgrades_kit_hooks(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(target)

    # Without --force, legacy kit hook paths conflict and write nothing.
    assert run_init(target, "--packs", "research-guard") == 1
    assert (target / "harness.toml").is_file()

    # With --force, kit/pack hooks upgrade to .harness/ and third-party hooks stay intact.
    assert run_init(target, "--packs", "research-guard", "--force") == 0
    doc = json.loads((target / ".claude" / "settings.json").read_text(encoding="utf-8"))
    cmds = [h["command"] for item in doc["hooks"]["PreToolUse"] for h in item["hooks"]]
    assert "python tools/meu_hook.py" in cmds
    assert 'python "${CLAUDE_PROJECT_DIR}/.harness/runtime/cli.py" hook pre --agent claude' in cmds
    assert (
        'python "${CLAUDE_PROJECT_DIR}/.harness/packs/research-guard/scripts/research_guard.py"'
        in cmds
    )
    assert check_structure.check_all(target) == []


def test_init_migration_removes_only_kit_owned_and_keeps_project_files(tmp_path: Path) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(target)
    (target / "scripts" / "custom.py").write_text("print('custom')\n", encoding="utf-8")
    (target / "scripts" / "harness" / "custom_local.py").write_text(
        "# local script\n", encoding="utf-8"
    )
    (target / "harness" / "notas.txt").write_text("notas do projeto\n", encoding="utf-8")

    assert run_init(target, "--packs", "research-guard", "--force") == 0

    assert (target / "scripts" / "custom.py").read_text(encoding="utf-8") == "print('custom')\n"
    assert (target / "scripts" / "harness" / "custom_local.py").read_text(
        encoding="utf-8"
    ) == "# local script\n"
    assert (target / "harness" / "notas.txt").read_text(encoding="utf-8") == "notas do projeto\n"
    assert not (target / "scripts" / "harness" / "cli.py").exists()
    assert not (target / "harness" / "core.toml").exists()
    assert not (target / "harness" / "baseline.json").exists()
    assert not (target / "harness" / "packs").exists()
    assert not (target / "harness.toml").exists()


def test_init_migration_dry_run_makes_zero_fs_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(target)
    before = snapshot(target)
    capsys.readouterr()

    assert run_init(target, "--packs", "research-guard", "--force", "--dry-run") == 0

    out = capsys.readouterr().out
    assert "migrate: .harness/config.toml" in out
    assert "remove: harness.toml" in out
    assert "remove: scripts/harness/cli.py" in out
    assert snapshot(target) == before


def test_init_migration_with_sync_config_migrates_and_patches_dotdir_config(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path)
    _seed_legacy_consumer(
        target,
        harness_toml_text=(
            "# comentario preservado\n"
            "[project]\n"
            'name = "legado"\n\n'
            "[packs]\n"
            'enabled = ["research-guard"]\n'
        ),
    )

    assert run_init(target, "--profile", "2", "--packs", "python", "--sync-config", "--force") == 0

    assert not (target / "harness.toml").exists()
    text = (target / ".harness" / "config.toml").read_text(encoding="utf-8")
    assert "# comentario preservado" in text
    cfg = config.load(target / ".harness" / "config.toml")
    assert cfg.profile == 2
    assert cfg.packs == ("python",)


def test_init_antigravity_dotdir_tree_structure(tmp_path: Path) -> None:
    target = make_target(tmp_path)

    assert run_init(target, "--packs", "python") == 0

    assert (target / "CLAUDE.md").is_file()
    assert (target / ".claude" / "settings.json").is_file()
    assert (target / ".claude" / "rules" / "core" / "security.md").is_file()
    assert (target / ".claude" / "rules" / "packs" / "python.md").is_file()
    assert (target / ".claude" / "agents" / "implementer.md").is_file()
    assert (target / ".claude" / "skills" / "spec-driven" / "SKILL.md").is_file()
    assert (target / ".harness" / "config.toml").is_file()
    assert (target / ".harness" / "core.toml").is_file()
    assert (target / ".harness" / "baseline.json").is_file()
    assert (target / ".harness" / "runtime" / "cli.py").is_file()
    assert check_structure.check_all(target) == []


def test_init_rewrites_installed_markdown_paths_preserving_cli_init_and_legacy_docs(
    tmp_path: Path,
) -> None:
    target = make_target(tmp_path)

    rc = init.main(
        [
            "--target",
            str(target),
            "--profile",
            "2",
            "--packs",
            "python,api-contracts,ai-engineering,research-guard,github,terraform",
        ],
        source=SOURCE,
        cwd=target,
    )
    assert rc == 0

    ai_security = (target / ".claude" / "rules" / "core" / "ai-security.md").read_text(
        encoding="utf-8"
    )
    assert ".harness/core.toml" in ai_security
    assert ".harness/baseline.json" in ai_security
    assert ".harness/config.toml" in ai_security
    assert not re.search(r"(?<![.\w/:])harness/core\.toml\b", ai_security)
    assert not re.search(r"(?<![.\w/:])harness/baseline\.json\b", ai_security)
    assert not re.search(r"(?<![.\w/:])harness\.toml\b", ai_security)

    for pack_rule in ("api-contracts.md", "github.md", "terraform.md"):
        rule_text = (target / ".claude" / "rules" / "packs" / pack_rule).read_text(encoding="utf-8")
        assert ".harness/packs/" in rule_text
        assert not re.search(r"(?<![.\w/:])harness/packs/", rule_text)
    terraform_text = (target / ".claude" / "rules" / "packs" / "terraform.md").read_text(
        encoding="utf-8"
    )
    assert ".harness/config.toml" in terraform_text
    assert not re.search(r"(?<![.\w/:])harness\.toml\b", terraform_text)

    auditor = (target / ".claude" / "agents" / "security-auditor.md").read_text(encoding="utf-8")
    assert ".harness/runtime/check_secrets.py" in auditor
    assert ".harness/baseline.json" in auditor
    assert not re.search(r"(?<![.\w/:])scripts/harness/", auditor)
    assert not re.search(r"(?<![.\w/:])harness/baseline\.json\b", auditor)

    mcp_skill = (target / ".claude" / "skills" / "mcp-governance" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert ".harness/mcp-catalog.toml" in mcp_skill
    assert not re.search(r"(?<![.\w/:])harness/mcp-catalog\.toml\b", mcp_skill)

    setup_files = dict(init.extra_skill_files(SOURCE, ("harness-setup",)))
    adocao = setup_files[".claude/skills/harness-setup/resources/adocao.md"].decode("utf-8")
    i03_line = next(line for line in adocao.splitlines() if line.startswith("| I-03 |"))
    i06_line = next(line for line in adocao.splitlines() if line.startswith("| I-06 |"))
    i10_line = next(line for line in adocao.splitlines() if line.startswith("| I-10 |"))
    assert "harness/core.toml" in i03_line
    assert ".harness/core.toml" not in i03_line
    assert "<ai-harness>/scripts/harness/validate_spec.py" in i06_line
    assert "scripts/harness/" in i10_line
    assert ".harness/runtime/" not in i10_line
    assert "`.harness/config.toml` (`harness.toml` em legado)" in adocao
    assert "(e um `harness.toml` legado é migrado byte a byte para `.harness/config.toml`)" in (
        adocao
    )
    assert "Se o `harness.toml` do Alvo ainda declarar" in adocao

    setup_skill = setup_files[".claude/skills/harness-setup/SKILL.md"].decode("utf-8")
    assert "<ai-harness>/scripts/harness/cli.py init" in setup_skill
    assert "(ou `harness.toml` legado, migrado automaticamente para `.harness/config.toml`)" in (
        setup_skill
    )

    sample = (
        b"Run `python scripts/harness/cli.py init --force` once.\r\n"
        b"Run `python scripts/harness/cli.py verify` in CI.\r\n"
        b"Keep origin/main:harness/core.toml ../scripts/harness/x.py "
        b"<ai-harness>/scripts/harness/cli.py .harness/runtime/verify.py "
        b".harness/packs/python/pack.toml unchanged.\r\n"
        b"Paths: harness/pbip-sanity-baseline.json harness/catalog.toml "
        b"harness/mcp-catalog.toml harness/baseline.json harness/core.toml "
        b"harness/packs/python/pack.toml harness.toml\r\n"
    )
    rewrite_md = init._rewrite_consumer_markdown  # pyright: ignore[reportPrivateUsage]
    rewritten = rewrite_md(sample, ".claude/rules/sample.md")
    decoded = rewritten.decode("utf-8")
    assert "python scripts/harness/cli.py init --force" in decoded
    assert "python .harness/runtime/cli.py verify" in decoded
    assert "origin/main:harness/core.toml" in decoded
    assert "../scripts/harness/x.py" in decoded
    assert "<ai-harness>/scripts/harness/cli.py" in decoded
    assert ".harness/runtime/verify.py" in decoded
    assert ".harness/packs/python/pack.toml" in decoded
    assert ".harness/pbip-sanity-baseline.json" in decoded
    assert ".harness/catalog.toml" in decoded
    assert ".harness/mcp-catalog.toml" in decoded
    assert ".harness/baseline.json" in decoded
    assert ".harness/core.toml" in decoded
    assert "harness.toml" not in decoded.replace(".harness/config.toml", "")
    assert ".harness/config.toml" in decoded
    assert "\r\n" in decoded
    assert rewrite_md(rewritten, ".claude/rules/sample.md") == rewritten

    with pytest.raises(init.InitError):
        rewrite_md(b"\xff\xfeinvalid", ".claude/rules/bad.md")


def test_init_migrates_pbip_sanity_baseline_atomically_and_guards_existing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_bytes = (
        b'{\r\n  "version": 1,\r\n  "entries": [\r\n'
        b'    {"path": "M.tmdl", "measure": "Pct", "rule": "dax-divide"}\r\n'
        b"  ]\r\n}\r\n"
    )

    # 1) Legacy layout with harness/pbip-sanity-baseline.json (without --packs bi-pbip):
    #    --dry-run writes nothing; --force migrates bytes and removes legacy & empty harness/.
    target_mig = make_target(tmp_path, "migrate")
    _seed_legacy_consumer(target_mig)
    (target_mig / "harness" / "pbip-sanity-baseline.json").write_bytes(legacy_bytes)
    before_dry = snapshot(target_mig)
    capsys.readouterr()

    assert run_init(target_mig, "--force", "--dry-run") == 0
    dry_out = capsys.readouterr().out
    assert "migrate: .harness/pbip-sanity-baseline.json" in dry_out
    assert "remove: harness/pbip-sanity-baseline.json" in dry_out
    assert snapshot(target_mig) == before_dry

    assert run_init(target_mig, "--force") == 0
    mig_out = capsys.readouterr().out
    assert "migrate: .harness/pbip-sanity-baseline.json" in mig_out
    assert "remove: harness/pbip-sanity-baseline.json" in mig_out
    assert (target_mig / ".harness" / "pbip-sanity-baseline.json").read_bytes() == legacy_bytes
    assert not (target_mig / "harness" / "pbip-sanity-baseline.json").exists()
    assert not (target_mig / "harness").exists()

    # 2) Both exist with identical bytes: keep destination, remove only legacy without warning.
    target_same = make_target(tmp_path, "identical")
    _seed_legacy_consumer(target_same)
    (target_same / ".harness").mkdir()
    (target_same / "harness" / "pbip-sanity-baseline.json").write_bytes(legacy_bytes)
    (target_same / ".harness" / "pbip-sanity-baseline.json").write_bytes(legacy_bytes)
    capsys.readouterr()

    assert run_init(target_same, "--force") == 0
    same_out = capsys.readouterr().out
    assert "remove: harness/pbip-sanity-baseline.json" in same_out
    assert "WARNING:" not in same_out
    assert (target_same / ".harness" / "pbip-sanity-baseline.json").read_bytes() == legacy_bytes
    assert not (target_same / "harness" / "pbip-sanity-baseline.json").exists()

    # 3) Both exist with divergent bytes (even with --force): keep both unchanged and emit WARNING:.
    target_div = make_target(tmp_path, "divergent")
    _seed_legacy_consumer(target_div)
    (target_div / ".harness").mkdir()
    legacy_div = (
        b'{"version": 1, "entries": ['
        b'{"path": "A.tmdl", "measure": "OldHidden", "rule": "dax-divide"}]}\n'
    )
    dotdir_div = (
        b'{"version": 1, "entries": ['
        b'{"path": "B.tmdl", "measure": "NewHidden", "rule": "dax-iferror"}]}\n'
    )
    (target_div / "harness" / "pbip-sanity-baseline.json").write_bytes(legacy_div)
    (target_div / ".harness" / "pbip-sanity-baseline.json").write_bytes(dotdir_div)
    capsys.readouterr()

    assert run_init(target_div, "--force") == 0
    div_out = capsys.readouterr().out
    warning_lines = [
        line
        for line in div_out.splitlines()
        if line.startswith("WARNING:") and "pbip-sanity-baseline.json" in line
    ]
    assert warning_lines
    assert "OldHidden" not in div_out
    assert "NewHidden" not in div_out
    assert (target_div / "harness" / "pbip-sanity-baseline.json").read_bytes() == legacy_div
    assert (target_div / ".harness" / "pbip-sanity-baseline.json").read_bytes() == dotdir_div

    # 4) apply() guard: refuse removing legacy baseline if target baseline does not exist on disk.
    target_guard = make_target(tmp_path, "apply_guard")
    (target_guard / "harness").mkdir()
    (target_guard / "harness" / "pbip-sanity-baseline.json").write_bytes(legacy_bytes)
    with pytest.raises(init.InitError, match="pbip-sanity-baseline.json"):
        init.apply(target_guard, [init.Action("harness/pbip-sanity-baseline.json", "remove", b"")])
    assert (target_guard / "harness" / "pbip-sanity-baseline.json").read_bytes() == legacy_bytes

    # 5) Symlink guard on legacy or target baseline fails with InitError without mutation.
    orig_is_symlink = Path.is_symlink

    target_sym_legacy = make_target(tmp_path, "sym_legacy")
    (target_sym_legacy / "harness").mkdir()
    sym_legacy_path = target_sym_legacy / "harness" / "pbip-sanity-baseline.json"
    sym_legacy_path.write_bytes(legacy_bytes)

    def _fake_is_symlink_legacy(self: Path) -> bool:
        return True if self == sym_legacy_path else orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _fake_is_symlink_legacy)
    before_sym_legacy = snapshot(target_sym_legacy)
    with pytest.raises(init.InitError, match="symlink"):
        init.plan(SOURCE, init.Options(target=target_sym_legacy, force=True))
    assert snapshot(target_sym_legacy) == before_sym_legacy

    target_sym_dotdir = make_target(tmp_path, "sym_dotdir")
    (target_sym_dotdir / "harness").mkdir()
    (target_sym_dotdir / "harness" / "pbip-sanity-baseline.json").write_bytes(legacy_bytes)
    (target_sym_dotdir / ".harness").mkdir()
    sym_dotdir_path = target_sym_dotdir / ".harness" / "pbip-sanity-baseline.json"
    sym_dotdir_path.write_bytes(legacy_bytes)

    def _fake_is_symlink_dotdir(self: Path) -> bool:
        return True if self == sym_dotdir_path else orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _fake_is_symlink_dotdir)
    before_sym_dotdir = snapshot(target_sym_dotdir)
    with pytest.raises(init.InitError, match="symlink"):
        init.plan(SOURCE, init.Options(target=target_sym_dotdir, force=True))
    assert snapshot(target_sym_dotdir) == before_sym_dotdir


def _find_legacy_consumer_md_violations(
    rel_path: str, text: str, *, allow_claude: bool = False
) -> list[str]:
    violations: list[str] = []
    if "..harness/" in text:
        violations.append(f"{rel_path}: contains '..harness/'")
    if ".harness/.harness/" in text:
        violations.append(f"{rel_path}: contains '.harness/.harness/'")
    if allow_claude:
        if ".claude/rules/project/project/" in text:
            violations.append(f"{rel_path}: contains '.claude/rules/project/project/'")
        if ".claude/rules/core/core/" in text:
            violations.append(f"{rel_path}: contains '.claude/rules/core/core/'")

    is_adocao = rel_path.endswith("/harness-setup/resources/adocao.md")
    patterns = (
        ("scripts/harness/", re.compile(r"(?<![.\w/:])scripts/harness/(?!cli\.py\s+init\b)")),
        ("harness/packs/", re.compile(r"(?<![.\w/:])harness/packs/")),
        ("harness/core.toml", re.compile(r"(?<![.\w/:])harness/core\.toml\b")),
        ("harness/baseline.json", re.compile(r"(?<![.\w/:])harness/baseline\.json\b")),
        ("harness/catalog.toml", re.compile(r"(?<![.\w/:])harness/catalog\.toml\b")),
        ("harness/mcp-catalog.toml", re.compile(r"(?<![.\w/:])harness/mcp-catalog\.toml\b")),
        (
            "harness/pbip-sanity-baseline.json",
            re.compile(r"(?<![.\w/:])harness/pbip-sanity-baseline\.json\b"),
        ),
        ("harness.toml", re.compile(r"(?<![.\w/:])harness\.toml\b")),
    )
    for idx, line in enumerate(text.splitlines(), start=1):
        lowered = line.lower()
        for label, pattern in patterns:
            if pattern.search(line) is None:
                continue
            if is_adocao and label == "harness/core.toml" and line.startswith("| I-03 |"):
                continue
            if is_adocao and label == "scripts/harness/" and line.startswith("| I-10 |"):
                continue
            if label == "harness.toml" and (
                ".harness/config.toml" in line
                or (
                    is_adocao
                    and (
                        line.startswith(("| I-03 |", "| I-10 |"))
                        or "legado" in lowered
                        or "ainda declarar" in lowered
                    )
                )
            ):
                continue
            violations.append(f"{rel_path}:{idx}: legacy `{label}` in {line.strip()}")
    return violations


def test_init_all_packs_and_skills_no_legacy_refs_and_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Req 4.4 (K-01): install all 16 packs and all non-meta skills, verify no leaks, init x2."""
    all_packs = sorted(config.SUPPORTED_PACKS)
    assert len(all_packs) == 16
    cat = config.load_catalog(SOURCE)
    non_meta_skills = sorted(name for name, spec in cat.skills.items() if spec.regime != "meta")
    assert len(non_meta_skills) >= 40

    target = make_target(tmp_path, "all-packs-skills")
    assert (
        run_init(
            target,
            "--profile",
            "3",
            "--packs",
            ",".join(all_packs),
            "--skills",
            ",".join(non_meta_skills),
        )
        == 0
    )

    installed_mds = {
        p.relative_to(target).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted((target / ".claude").rglob("*.md"))
        if p.is_file()
    }
    setup_mds = {
        rel: raw.decode("utf-8")
        for rel, raw in init.extra_skill_files(SOURCE, ("harness-setup",))
        if rel.endswith(".md")
    }
    assert ".claude/skills/harness-setup/SKILL.md" in setup_mds

    violations = [
        v
        for rel, text in sorted({**installed_mds, **setup_mds}.items())
        for v in _find_legacy_consumer_md_violations(rel, text)
    ]
    assert violations == []
    assert check_structure.check_references(target) == []

    capsys.readouterr()
    assert (
        run_init(
            target,
            "--profile",
            "3",
            "--packs",
            ",".join(all_packs),
            "--skills",
            ",".join(non_meta_skills),
        )
        == 0
    )
    second_out = capsys.readouterr().out
    summary = next(line for line in second_out.splitlines() if line.startswith("Summary:"))
    for zero_bucket in (
        "0 create",
        "0 overwrite",
        "0 conflict",
        "0 merge",
        "0 migrate",
        "0 remove",
    ):
        assert zero_bucket in summary, second_out


def test_template_includes_gardening_comment_block() -> None:
    import tomllib

    template_path = SOURCE / "harness" / "templates" / "harness.toml"
    text = template_path.read_text(encoding="utf-8")

    commented_lines = [line for line in text.splitlines() if line.lstrip().startswith("#")]
    commented = "\n".join(commented_lines)

    assert "# [gardening]" in commented
    assert "# [gardening.baseline]" in commented
    for expected in (
        "window_days = 30",
        "zero_audit_days = 7",
        "top_hotspots = 15",
        'gardening_branch_prefixes = ["gardening/"]',
        "max_files_per_commit = 4",
        "max_lines_per_commit = 100",
        "max_waivers = 0",
        "max_suppressions = 0",
        "max_boundary_exceptions = 0",
    ):
        assert expected in commented, f"template missing commented gardening entry `{expected}`"

    rendered = init.render_harness_toml(SOURCE, "meu-servico", ("python",))
    decoded = rendered.decode("utf-8")
    assert 'name = "meu-servico"\n' in decoded
    assert 'enabled = ["python"]\n' in decoded
    assert "# [gardening]" in decoded
    assert "# [gardening.baseline]" in decoded

    parsed = tomllib.loads(decoded)
    assert "gardening" not in parsed
    assert parsed["project"]["name"] == "meu-servico"
    assert parsed["packs"]["enabled"] == ["python"]


# Multi-provider projection (unified-multi-provider, Tarefa 3).


def test_init_claude_respects_skip_templates_and_keeps_project_files(tmp_path: Path) -> None:
    target = make_target(tmp_path, "proj-claude-skip")
    (target / ".harness").mkdir()
    (target / ".harness" / "config.toml").write_text(
        '[project]\nname = "skip"\nproviders = ["claude"]\n\n'
        '[init]\nskip_templates = ["product"]\n',
        encoding="utf-8",
    )

    assert run_init(target, "--agent", "claude") == 0
    assert not (target / ".claude" / "rules" / "project" / "product.md").exists()
    assert (target / ".claude" / "rules" / "project" / "tech.md").is_file()

    claude_md = target / "CLAUDE.md"
    claude_md.write_text("@CLAUDE.md\n# Nota local\n", encoding="utf-8")
    assert run_init(target, "--agent", "claude", "--force") == 0
    assert claude_md.read_text(encoding="utf-8") == "@CLAUDE.md\n# Nota local\n"


def test_init_claude_settings_merge_and_conflict_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = make_target(tmp_path, "proj-claude-merge")
    settings_path = target / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    initial_doc = {
        "permissions": {"allow": ["Read"]},
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": "echo third-party", "timeout": 5}],
                }
            ]
        },
    }
    settings_path.write_text(json.dumps(initial_doc, indent=2) + "\n", encoding="utf-8")

    assert run_init(target, "--agent", "claude") == 0
    out = capsys.readouterr().out
    assert "merge: .claude/settings.json" in out
    merged = json.loads(settings_path.read_text(encoding="utf-8"))
    assert merged["permissions"] == {"allow": ["Read"]}
    pre_cmds = [h["command"] for g in merged["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert "echo third-party" in pre_cmds
    assert 'python "${CLAUDE_PROJECT_DIR}/.harness/runtime/cli.py" hook pre --agent claude' in (
        pre_cmds
    )

    # Simulate conflict on kit handler without --force: zero mutations.
    for group in merged["hooks"]["PreToolUse"]:
        for handler in group["hooks"]:
            if ".harness/runtime/cli.py" in handler.get("command", ""):
                handler["timeout"] = 99
    settings_path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    (target / ".harness" / "core.toml").unlink()
    before = snapshot(target)
    capsys.readouterr()

    assert run_init(target, "--agent", "claude") == 1
    conflict_out = capsys.readouterr().out
    assert "conflict: .claude/settings.json" in conflict_out
    assert "nothing was written" in conflict_out
    assert snapshot(target) == before

    # With --force, only the kit handler is reset; third-party entries remain intact.
    assert run_init(target, "--agent", "claude", "--force") == 0
    fixed = json.loads(settings_path.read_text(encoding="utf-8"))
    assert fixed["permissions"] == {"allow": ["Read"]}
    all_cmds = [h["command"] for g in fixed["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert "echo third-party" in all_cmds
    kit_pre = [
        h
        for g in fixed["hooks"]["PreToolUse"]
        for h in g["hooks"]
        if ".harness/runtime/cli.py" in h.get("command", "")
    ]
    assert len(kit_pre) == 1
    assert kit_pre[0]["timeout"] == 30


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--agent", "cursor"], "unsupported --agent `cursor`"),
        (["--agent=codex"], "unsupported --agent `codex`"),
        (["--agent"], "--agent needs a value"),
        (["--catalog", "--agent", "claude"], "--catalog and --recommend cannot be combined"),
    ],
)
def test_init_rejects_invalid_agent_arguments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    target = make_target(tmp_path)

    assert run_init(target, *args) == 1
    assert message in capsys.readouterr().out
    assert files_under(target) == set()


def test_global_claude_config_is_never_a_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    target = home / ".claude" / "settings"
    target.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)

    assert run_init(target, "--agent", "claude") == 1
    assert "~/.claude/" in capsys.readouterr().out
    assert files_under(target) == set()

    custom_cfg = tmp_path / "custom_claude_cfg"
    custom_cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(custom_cfg))
    assert run_init(custom_cfg, "--agent", "claude") == 1
    assert "$CLAUDE_CONFIG_DIR" in capsys.readouterr().out
    assert files_under(custom_cfg) == set()


def test_init_claude_rejects_symlink_settings_or_claude_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = make_target(tmp_path, "proj-claude-sym")
    settings_path = target / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{}\n", encoding="utf-8")
    outside = tmp_path / "outside.json"
    outside.write_text("{}\n", encoding="utf-8")
    orig_is_symlink = Path.is_symlink
    orig_resolve = Path.resolve

    def fake_is_symlink(self: Path) -> bool:
        return self == settings_path or orig_is_symlink(self)

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        return outside if self == settings_path else orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(init.InitError, match=r"(?i)symlink|outside"):
        init.plan(SOURCE, init.Options(target=target, agent="claude", agent_explicit=True))
    assert files_under(target) == {".claude/settings.json"}
