"""Tests for the explicit harness environment diagnostics (scripts/harness/doctor.py)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path

import doctor
import init
import pytest
from config import Gate, HarnessConfig
from config_fixtures import write_core, write_pack
from verify import RunResult

UV_GATES = """
[[gates]]
name = "lint"
command = ["uv", "run", "ruff", "check", "."]
hint = "h"
group = "harness"
"""


class FakeRunner:
    def __init__(self, results: dict[tuple[str, ...], RunResult] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, command: Sequence[str], timeout: int) -> RunResult:
        assert timeout == doctor.PROBE_TIMEOUT
        key = tuple(command)
        self.calls.append(key)
        return self.results.get(key, RunResult(0, "tool 1.0\n"))


def harness_config(*gates: Gate) -> HarnessConfig:
    return HarnessConfig("demo", (), (), tuple(gates))


def gate(name: str, command: tuple[str, ...], group: str = "harness") -> Gate:
    return Gate(name, command, "fix it", group)


def only_uv(name: str) -> str | None:
    return "C:/tools/uv.exe" if name == "uv" else None


def write_repo(root: Path, project: str = "", hooks: str = '{"hooks": {}}') -> Path:
    """A repository with harness/core.toml, harness.toml, .claude/settings.json and .venv."""
    write_core(root)
    (root / ".venv").mkdir()
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text(hooks, encoding="utf-8")
    path = root / "harness.toml"
    path.write_text(project, encoding="utf-8")
    return path


def by_name(checks: Sequence[doctor.Check]) -> dict[str, doctor.Check]:
    return {check.name: check for check in checks}


def test_diagnose_probes_only_allowlisted_harness_tools(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    cfg = harness_config(
        gate("lint", ("uv", "run", "ruff", "check", ".")),
        gate("types", ("uv", "run", "pyright")),
        gate("tests", ("uv", "run", "pytest")),
        gate("custom", ("uv", "run", "mytool")),
        gate("node", ("npm", "test"), group="stack"),
        gate("specs", ("python", "scripts/harness/validate_spec.py")),
    )
    runner = FakeRunner()
    found = {"uv": "C:/tools/uv.exe", "npm": "C:/tools/npm.cmd"}

    checks = doctor.diagnose(cfg, runner=runner, which=found.get, root=tmp_path)

    assert all(check.ok for check in checks)
    assert [check.name for check in checks] == [
        "executable:npm",
        "executable:uv",
        "uv",
        "venv",
        "pyright",
        "pytest",
        "ruff",
    ]
    assert runner.calls == [
        ("uv", "--version"),
        ("uv", "run", "--no-sync", "pyright", "--version"),
        ("uv", "run", "--no-sync", "pytest", "--version"),
        ("uv", "run", "--no-sync", "ruff", "--version"),
    ]


def test_diagnose_reports_stale_uv_shim_with_reinstall_hint(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    cfg = harness_config(gate("types", ("uv", "run", "pyright")))
    command = ("uv", "run", "--no-sync", "pyright", "--version")
    runner = FakeRunner({command: RunResult(1, "Failed to canonicalize script path")})

    checks = doctor.diagnose(cfg, runner=runner, which=only_uv, root=tmp_path)

    failed = [check for check in checks if not check.ok]
    assert len(failed) == 1
    assert "stale" in failed[0].detail
    assert "uv sync --reinstall" in failed[0].hint


def test_diagnose_reports_a_failing_probe(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    cfg = harness_config(gate("lint", ("uv", "run", "ruff", "check")))
    runner = FakeRunner({("uv", "--version"): RunResult(2, "\n  broken install\n")})

    checks = by_name(doctor.diagnose(cfg, runner=runner, which=only_uv, root=tmp_path))

    assert not checks["uv"].ok
    assert checks["uv"].detail == "probe failed with exit code 2: broken install"


def test_diagnose_reports_missing_venv_without_probing_tools(tmp_path: Path) -> None:
    cfg = harness_config(gate("types", ("uv", "run", "pyright")))
    runner = FakeRunner()

    checks = by_name(doctor.diagnose(cfg, runner=runner, which=only_uv, root=tmp_path))

    assert not checks["venv"].ok
    assert "uv sync" in checks["venv"].hint
    assert runner.calls == [("uv", "--version")]


def test_diagnose_reports_missing_stack_executable_without_running_it(tmp_path: Path) -> None:
    cfg = harness_config(gate("node", ("npm", "test"), group="stack"))
    runner = FakeRunner()

    checks = doctor.diagnose(cfg, runner=runner, which=lambda _name: None, root=tmp_path)

    assert checks == (
        doctor.Check(
            "executable:npm", False, "not found on PATH", "Install `npm` or fix the gate command."
        ),
    )
    assert runner.calls == []


@pytest.mark.parametrize(("version", "ok"), [((3, 11), True), ((3, 13), True), ((3, 10), False)])
def test_python_version_floor(version: tuple[int, int], ok: bool) -> None:
    check = doctor.check_python(version, "C:/Python/python.exe")

    assert check.ok is ok
    assert check.detail == f"{version[0]}.{version[1]} at C:/Python/python.exe"
    assert bool(check.hint) is not ok


def test_hooks_file_is_checked(tmp_path: Path) -> None:
    hooks = tmp_path / ".claude" / "settings.json"

    assert doctor.check_hooks_file(tmp_path).detail == ".claude/settings.json is missing"
    hooks.parent.mkdir()
    hooks.write_text("{", encoding="utf-8")
    assert doctor.check_hooks_file(tmp_path).detail.startswith(
        ".claude/settings.json does not parse"
    )
    hooks.write_text("[]", encoding="utf-8")
    assert not doctor.check_hooks_file(tmp_path).ok
    hooks.write_text(
        json.dumps({"hooks": {"PreToolUse": [], "PostToolUse": []}}),
        encoding="utf-8",
    )
    assert doctor.check_hooks_file(tmp_path) == doctor.Check(
        "hooks", True, ".claude/settings.json parses (2 event(s))"
    )


def test_run_checks_passes_on_a_healthy_repository(tmp_path: Path) -> None:
    path = write_repo(tmp_path, UV_GATES)
    write_core_bundle(tmp_path)
    runner = FakeRunner()

    checks = doctor.run_checks(
        runner=runner,
        which=only_uv,
        root=tmp_path,
        config_path=path,
        version=(3, 11),
        executable="python",
    )

    assert [check.name for check in checks] == [
        "kit-version",
        "python",
        "config",
        "hooks",
        "core-bundle",
        "local-agents",
        "rules",
        "executable:uv",
        "uv",
        "venv",
        "ruff",
    ]
    assert all(check.ok for check in checks)
    assert (
        by_name(checks)["config"].detail
        == "harness/core.toml + harness.toml loaded (1 gate(s), packs: none)"
    )


def test_enabled_pack_must_be_installed(tmp_path: Path) -> None:
    path = write_repo(tmp_path, '[packs]\nenabled = ["python", "node"]\n')
    write_pack(tmp_path, "python")

    checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=tmp_path, config_path=path)
    )

    assert not checks["config"].ok
    assert "harness/packs/node/pack.toml does not exist" in checks["config"].detail
    assert checks["pack:python"].ok
    assert not checks["pack:node"].ok
    assert checks["pack:node"].hint == "Run `python scripts/harness/cli.py init --packs node`."


def test_installed_packs_pass(tmp_path: Path) -> None:
    path = write_repo(tmp_path, '[packs]\nenabled = ["python"]\n')
    write_pack(tmp_path, "python")

    checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=tmp_path, config_path=path)
    )

    assert checks["config"].ok
    assert checks["config"].detail.endswith("(0 gate(s), packs: python)")
    assert checks["pack:python"].detail == "harness/packs/python/pack.toml"


def test_missing_core_config_is_reported(tmp_path: Path) -> None:
    path = write_repo(tmp_path)
    (tmp_path / "harness" / "core.toml").unlink()

    checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=tmp_path, config_path=path)
    )

    assert not checks["config"].ok
    assert "harness/core.toml does not exist" in checks["config"].detail


@pytest.mark.parametrize("text", ["[[gates]\n", "packs = 1\n", '[packs]\nenabled = "python"\n'])
def test_enabled_packs_reader_is_lenient(tmp_path: Path, text: str) -> None:
    path = tmp_path / "harness.toml"
    path.write_text(text, encoding="utf-8")

    assert doctor.enabled_packs(path) == ()
    assert doctor.enabled_packs(tmp_path / "missing.toml") == ()


def test_main_reports_failures_with_fix_hints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_repo(tmp_path, hooks="{")

    code = doctor.main([], runner=FakeRunner(), which=only_uv, root=tmp_path, config_path=path)

    out = capsys.readouterr().out
    assert code == 1
    assert "[FAIL] hooks: .claude/settings.json does not parse" in out
    assert "  Fix: Restore .claude/settings.json" in out
    assert out.splitlines()[-1] == "DOCTOR FAILED"


def test_main_passes_on_a_healthy_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_repo(tmp_path)
    write_core_bundle(tmp_path)

    code = doctor.main([], runner=FakeRunner(), which=only_uv, root=tmp_path, config_path=path)

    assert code == 0
    assert capsys.readouterr().out.splitlines()[-1] == "DOCTOR PASSED"


def test_main_rejects_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert doctor.main(["--fix"]) == 1
    assert "usage: doctor.py" in capsys.readouterr().out


def test_report_ends_with_deterministic_status() -> None:
    passed = doctor.render((doctor.Check("python", True, "3.11"),))
    failed = doctor.render((doctor.Check("python", False, "too old", "install it"),))

    assert passed.splitlines() == ["[PASS] python: 3.11", "DOCTOR PASSED"]
    assert failed.splitlines() == ["[FAIL] python: too old", "  Fix: install it", "DOCTOR FAILED"]


def test_local_agents_check_pass_and_fail(tmp_path: Path) -> None:
    clean = doctor.check_local_agents(tmp_path)
    assert clean.ok is True
    assert clean.name == "local-agents"

    agents_dir = tmp_path / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "custom-researcher.md").write_text(
        "---\nname: researcher\n---\n", encoding="utf-8"
    )

    failing = doctor.check_local_agents(tmp_path)
    assert failing.ok is False
    assert failing.name == "local-agents"
    assert "researcher" in failing.detail
    assert "allow_override" in failing.hint

    (tmp_path / "harness.toml").write_text(
        '[agents]\nallow_override = ["researcher"]\n', encoding="utf-8"
    )
    overridden = doctor.check_local_agents(tmp_path)
    assert overridden.ok is True

    (agents_dir / "self.md").write_text("# self\n", encoding="utf-8")
    reserved = doctor.check_local_agents(tmp_path)
    assert reserved.ok is False
    assert "self" in reserved.detail


def write_core_bundle(root: Path) -> None:
    """Create the standalone Core Bundle files under `.claude/`."""
    for rule in init.CORE_RULES:
        rules_dir = (
            root / ".claude" / "rules" / "core"
            if (root / ".harness").is_dir()
            else root / ".claude" / "rules"
        )
        path = rules_dir / rule
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# rule\n", encoding="utf-8")
    for agent in init.CORE_AGENTS:
        path = root / ".claude" / "agents" / f"{agent}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {agent}\n---\n# {agent}\n", encoding="utf-8")
    for skill in init.CORE_SKILLS:
        path = root / ".claude" / "skills" / skill / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {skill}\ndescription: {'d' * 40}\n---\n", encoding="utf-8")


def test_main_external_repo_root_and_config_passes_without_local_hooks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "external_target"
    target.mkdir()
    ext_cfg = tmp_path / "external-harness.toml"
    ext_cfg.write_text('[project]\nname = "ext"\n', encoding="utf-8")

    code = doctor.main(
        ["--repo-root", str(target), "--config", str(ext_cfg)],
        runner=FakeRunner(),
        which=only_uv,
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "[PASS] hooks: external mode" in out
    assert out.splitlines()[-1] == "DOCTOR PASSED"


def test_doctor_validates_core_bundle_and_pack_items_standalone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_home = tmp_path / "no-home"
    monkeypatch.setenv("HOME", str(empty_home))
    monkeypatch.setenv("USERPROFILE", str(empty_home))

    repo = tmp_path / "repo"
    path = write_repo(repo, '[packs]\nenabled = ["data-engineering"]\n')
    write_core_bundle(repo)
    write_pack(
        repo,
        "data-engineering",
        'skills = ["medallion-lakeflow"]\nagents = ["custom-specialist"]\n',
    )
    skill_file = repo / ".claude" / "skills" / "medallion-lakeflow" / "SKILL.md"
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text(
        f"---\nname: medallion-lakeflow\ndescription: {'d' * 40}\n---\n", encoding="utf-8"
    )
    agent_file = repo / ".claude" / "agents" / "custom-specialist.md"
    agent_file.write_text("---\nname: custom-specialist\n---\n", encoding="utf-8")

    core_ok = doctor.check_core_bundle(repo)
    assert core_ok.name == "core-bundle"
    assert core_ok.ok is True

    pack_ok = by_name(doctor.check_packs(repo, ("data-engineering",)))["pack:data-engineering"]
    assert pack_ok.ok is True

    checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo, config_path=path)
    )
    assert checks["core-bundle"].ok is True
    assert checks["pack:data-engineering"].ok is True

    # Missing Core Bundle rule, agent or skill fails core-bundle check
    (repo / ".claude" / "rules" / "ai-security.md").unlink()
    (repo / ".claude" / "agents" / "implementer.md").unlink()
    (repo / ".claude" / "skills" / "spec-driven" / "SKILL.md").unlink()
    core_fail = doctor.check_core_bundle(repo)
    assert core_fail.name == "core-bundle"
    assert core_fail.ok is False
    assert "ai-security.md" in core_fail.detail
    assert "implementer" in core_fail.detail
    assert "spec-driven" in core_fail.detail

    # Missing pack skill or agent fails pack check even when pack.toml exists
    write_core_bundle(repo)
    skill_file.unlink()
    agent_file.unlink()
    pack_fail = by_name(doctor.check_packs(repo, ("data-engineering",)))["pack:data-engineering"]
    assert pack_fail.ok is False
    assert "medallion-lakeflow" in pack_fail.detail
    assert "custom-specialist" in pack_fail.detail


def test_doctor_reports_version_0_6_0_and_exits_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_home = tmp_path / "no-home"
    monkeypatch.setenv("HOME", str(empty_home))
    monkeypatch.setenv("USERPROFILE", str(empty_home))

    assert doctor.KIT_VERSION == "0.26.0"
    assert doctor.check_version() == doctor.Check(
        "kit-version", True, "ai-harness 0.26.0 (standalone)"
    )

    repo = tmp_path / "repo"
    path = write_repo(repo)
    write_core_bundle(repo)

    code = doctor.main([], runner=FakeRunner(), which=only_uv, root=repo, config_path=path)

    out = capsys.readouterr().out
    assert code == 0
    assert "0.26.0" in out
    assert "[PASS] kit-version: ai-harness 0.26.0 (standalone)" in out
    assert "[PASS] core-bundle:" in out
    assert out.splitlines()[-1] == "DOCTOR PASSED"


def test_doctor_core_skills_matches_six_universal_skills() -> None:
    assert doctor.CORE_SKILLS == (
        "spec-fast-track",
        "spec-driven",
        "review",
        "fix-bug",
        "write-tests",
        "git-worktree-flow",
    )
    assert (
        doctor.check_core_bundle(doctor.REPO_ROOT).detail == "4 rules, 5 agents, 6 skills present"
    )


def test_doctor_validates_profile_and_enabled_skills(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    path = write_repo(
        repo,
        '[project]\nname = "app"\nprofile = 2\n\n'
        '[skills]\nenabled = ["verify-app", "schema-drift-gatekeeper"]\n',
    )
    write_core_bundle(repo)
    shutil.copy2(init.SOURCE_ROOT / "harness" / "catalog.toml", repo / "harness" / "catalog.toml")

    checks_missing = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo, config_path=path)
    )
    assert "selected-skills" in checks_missing
    assert not checks_missing["selected-skills"].ok
    for slug in (
        "repo-map",
        "pr-impact-analysis",
        "verify-app",
        "schema-drift-gatekeeper",
        "data-contracts-odcs",
    ):
        assert slug in checks_missing["selected-skills"].detail

    for slug in (
        "repo-map",
        "pr-impact-analysis",
        "verify-app",
        "schema-drift-gatekeeper",
        "data-contracts-odcs",
    ):
        skill_file = repo / ".claude" / "skills" / slug / "SKILL.md"
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        skill_file.write_text(
            f"---\nname: {slug}\ndescription: {'d' * 40}\n---\n", encoding="utf-8"
        )

    checks_ok = doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo, config_path=path)
    assert all(check.ok for check in checks_ok)
    assert by_name(checks_ok)["selected-skills"].ok


def test_harness_config_positional_backward_compatibility() -> None:
    cfg = HarnessConfig("demo", (), (), (), ("python",))
    assert cfg.packs == ("python",)
    assert cfg.profile is None


def test_doctor_ecosystem_check_conditional_and_sha256_lf_verified(tmp_path: Path) -> None:
    import hashlib

    single = tmp_path / "single"
    single_cfg = write_repo(single)
    write_core_bundle(single)
    single_checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=single, config_path=single_cfg)
    )
    assert "ecosystem" not in single_checks

    repo = tmp_path / "eco"
    contracts = repo / "contracts"
    contracts.mkdir(parents=True)
    schema = contracts / "item.v1.schema.json"
    schema.write_bytes(b'{\r\n  "type": "object"\r\n}\r\n')
    digest = hashlib.sha256(b'{\n  "type": "object"\n}\n').hexdigest()
    (contracts / "item.v1.schema.sha256").write_text(
        f"{digest}  contracts/item.v1.schema.json\n", encoding="utf-8"
    )
    eco_cfg = write_repo(
        repo,
        '[project]\nname = "catalog"\n\n[ecosystem]\nname = "catalog-service"\n'
        'role = "producer"\npeers = ["public-storefront"]\n'
        'contracts = ["contracts/item.v1.schema.json", "contracts/item.v1.schema.sha256"]\n',
    )
    write_core_bundle(repo)

    ok_checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo, config_path=eco_cfg)
    )
    assert ok_checks["ecosystem"].ok
    assert "role=producer" in ok_checks["ecosystem"].detail

    schema.write_bytes(b'{"type": "string"}\n')
    bad_checks = by_name(
        doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo, config_path=eco_cfg)
    )
    assert not bad_checks["ecosystem"].ok
    assert "digest mismatch" in bad_checks["ecosystem"].detail

    sym_repo = tmp_path / "sym-eco"
    (sym_repo / "contracts").mkdir(parents=True)
    outside_contract = tmp_path / "outside.schema.json"
    outside_contract.write_text('{"type": "object"}\n', encoding="utf-8")
    sym_contract = sym_repo / "contracts" / "item.v1.schema.json"
    sym_cfg = write_repo(
        sym_repo,
        '[project]\nname = "sym"\n\n[ecosystem]\nrole = "consumer"\n'
        'contracts = ["contracts/item.v1.schema.json"]\n',
    )
    write_core_bundle(sym_repo)
    try:
        sym_contract.symlink_to(outside_contract)
    except (OSError, NotImplementedError):
        pass
    else:
        sym_checks = by_name(
            doctor.run_checks(
                runner=FakeRunner(), which=only_uv, root=sym_repo, config_path=sym_cfg
            )
        )
        assert not sym_checks["ecosystem"].ok
        assert "symlink" in sym_checks["ecosystem"].detail


def _write_dotdir_repo(root: Path, project: str = "", hooks: str = '{"hooks": {}}') -> Path:
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    (root / ".harness" / "core.toml").write_text("", encoding="utf-8")
    (root / ".venv").mkdir(exist_ok=True)
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / "settings.json").write_text(hooks, encoding="utf-8")
    cfg = root / ".harness" / "config.toml"
    cfg.write_text(project, encoding="utf-8")
    return cfg


def test_doctor_validates_dotdir_consumer_without_pack_rules_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "dotdir-consumer"
    _write_dotdir_repo(
        repo,
        '[project]\nname = "app"\nprofile = 2\n\n[packs]\nenabled = ["data-engineering"]\n',
    )
    write_core_bundle(repo)
    shutil.copy2(init.SOURCE_ROOT / "harness" / "catalog.toml", repo / ".harness" / "catalog.toml")
    pack_manifest = repo / ".harness" / "packs" / "data-engineering" / "pack.toml"
    pack_manifest.parent.mkdir(parents=True, exist_ok=True)
    pack_manifest.write_text(
        '[pack]\nname = "data-engineering"\ndescription = "Data pack."\n'
        'rules = ["rules/medallion.md"]\nskills = ["medallion-lakeflow"]\n',
        encoding="utf-8",
    )
    for slug in ("repo-map", "pr-impact-analysis", "medallion-lakeflow"):
        skill = repo / ".claude" / "skills" / slug / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {slug}\ndescription: {'d' * 40}\n---\n", encoding="utf-8")
    pack_rule = repo / ".claude" / "rules" / "packs" / "medallion.md"
    pack_rule.parent.mkdir(parents=True, exist_ok=True)
    pack_rule.write_text('---\npaths:\n  - "**/*.py"\n---\n# m\n', encoding="utf-8")

    checks = by_name(doctor.run_checks(runner=FakeRunner(), which=only_uv, root=repo))

    assert checks["config"].ok
    assert (
        checks["config"].detail
        == ".harness/core.toml + .harness/config.toml loaded (0 gate(s), packs: data-engineering)"
    )
    assert checks["pack:data-engineering"].ok
    assert checks["pack:data-engineering"].detail == ".harness/packs/data-engineering/pack.toml"
    assert checks["selected-skills"].ok
    assert checks["local-agents"].ok
    assert doctor.main([], runner=FakeRunner(), which=only_uv, root=repo) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "DOCTOR PASSED"


def test_doctor_messages_match_active_layout_paths(tmp_path: Path) -> None:
    dotdir = tmp_path / "dotdir"
    _write_dotdir_repo(dotdir, '[packs]\nenabled = ["node"]\n')
    (dotdir / ".harness" / "core.toml").unlink()
    (dotdir / ".claude" / "settings.json").unlink()
    agents_dir = dotdir / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "custom-researcher.md").write_text(
        "---\nname: researcher\n---\n", encoding="utf-8"
    )

    dot_checks = by_name(doctor.run_checks(runner=FakeRunner(), which=only_uv, root=dotdir))

    assert not dot_checks["config"].ok
    assert ".harness/core.toml" in dot_checks["config"].detail
    assert ".harness/config.toml" in dot_checks["config"].hint
    assert ".harness/runtime/config.py" in dot_checks["config"].hint
    assert not dot_checks["hooks"].ok
    assert ".harness/runtime/cli.py" in dot_checks["hooks"].hint
    assert ".harness/runtime/check_structure.py" in dot_checks["hooks"].hint
    assert not dot_checks["pack:node"].ok
    assert ".harness/config.toml" in dot_checks["pack:node"].detail
    assert ".harness/packs/node/pack.toml" in dot_checks["pack:node"].detail
    assert ".harness/runtime/cli.py" in dot_checks["pack:node"].hint
    assert not dot_checks["local-agents"].ok
    assert ".harness/config.toml [agents].allow_override" in dot_checks["local-agents"].hint

    src = tmp_path / "source"
    write_repo(src, '[packs]\nenabled = ["node"]\n')
    (src / "harness" / "core.toml").unlink()
    src_checks = by_name(doctor.run_checks(runner=FakeRunner(), which=only_uv, root=src))
    assert "harness/core.toml" in src_checks["config"].detail
    assert "scripts/harness/config.py" in src_checks["config"].hint
    assert "scripts/harness/cli.py" in src_checks["pack:node"].hint


def test_doctor_check_ecosystem_validates_spec_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import config

    repo = tmp_path / "repo"
    cfg_path = write_repo(
        repo,
        '[project]\nname = "orders-api"\n\n'
        '[ecosystem]\nname = "orders-api"\nrole = "hybrid"\n'
        'owned_edges = ["orders-to-storefront"]\n',
    )
    write_core_bundle(repo)
    cfg = config.load(cfg_path)
    lock_path = repo / ".spec-lock.json"

    valid_lock = {
        "schema_version": "xrepo-lock-v1",
        "edges": {
            "orders-to-storefront": {
                "owner_repo": "orders-api",
                "interaction_class": "api_data",
                "contract_digest": "jcs-sha256-v1:" + ("a" * 64),
                "anchor_ref": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
                "sealed_stage": "post_merge",
                "updated_at": "2026-12-21T12:00:00Z",
            }
        },
    }
    lock_path.write_text(json.dumps(valid_lock), encoding="utf-8")
    valid_check = doctor.check_ecosystem(repo, cfg)
    assert valid_check.name == "ecosystem"
    assert valid_check.ok is True

    lock_path.write_text("{invalid json", encoding="utf-8")
    invalid_json_check = doctor.check_ecosystem(repo, cfg)
    assert invalid_json_check.ok is False

    lock_path.write_text(json.dumps(valid_lock), encoding="utf-8")
    orig_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        return True if self.name == ".spec-lock.json" else orig_is_symlink(self)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "is_symlink", fake_is_symlink)
        sym_check = doctor.check_ecosystem(repo, cfg)
    assert sym_check.ok is False
    assert "symlink" in sym_check.detail.lower()

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(valid_lock), encoding="utf-8")
    orig_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        return outside if self.name == ".spec-lock.json" else orig_resolve(self, strict=strict)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "resolve", fake_resolve)
        escape_check = doctor.check_ecosystem(repo, cfg)
    assert escape_check.ok is False
    assert "escape" in escape_check.detail.lower()

    for mutable_anchor in ("main", "master", "latest", "HEAD", "refs/heads/main", "origin/main"):
        bad_lock = {
            "schema_version": "xrepo-lock-v1",
            "edges": {
                "orders-to-storefront": {
                    "owner_repo": "orders-api",
                    "interaction_class": "api_data",
                    "contract_digest": "jcs-sha256-v1:" + ("a" * 64),
                    "anchor_ref": mutable_anchor,
                    "sealed_stage": "post_merge",
                    "updated_at": "2026-12-21T12:00:00Z",
                }
            },
        }
        lock_path.write_text(json.dumps(bad_lock), encoding="utf-8")
        anchor_check = doctor.check_ecosystem(repo, cfg)
        assert anchor_check.ok is False
        assert mutable_anchor.lower() in anchor_check.detail.lower()

    for invalid_anchor in ("../escape", "tag\\bad", "v1.0 bad", "v1.0\x00bad"):
        bad_lock = {
            "schema_version": "xrepo-lock-v1",
            "edges": {
                "orders-to-storefront": {
                    "owner_repo": "orders-api",
                    "interaction_class": "api_data",
                    "contract_digest": "jcs-sha256-v1:" + ("a" * 64),
                    "anchor_ref": invalid_anchor,
                    "sealed_stage": "post_merge",
                    "updated_at": "2026-12-21T12:00:00Z",
                }
            },
        }
        lock_path.write_text(json.dumps(bad_lock), encoding="utf-8")
        anchor_check = doctor.check_ecosystem(repo, cfg)
        assert anchor_check.ok is False
        assert "anchor_ref" in anchor_check.detail.lower()


def test_doctor_claude_single_provider_detects_missing_hooks_and_core_bundle(
    tmp_path: Path,
) -> None:
    target = tmp_path / "claude-broken"
    target.mkdir()
    assert init.main(["--target", str(target), "--agent", "claude", "--profile", "1"]) == 0

    (target / ".claude" / "settings.json").unlink()
    (target / ".claude" / "rules" / "core" / "security.md").unlink()

    checks = by_name(doctor.run_checks(runner=FakeRunner(), which=only_uv, root=target))
    assert not checks["hooks"].ok
    assert ".claude/settings.json" in checks["hooks"].detail
    assert not checks["core-bundle"].ok
    assert ".claude/rules/core/security.md" in checks["core-bundle"].detail


def test_doctor_all_providers_checks_pack_items_in_both_trees(tmp_path: Path) -> None:
    target = tmp_path / "mixed-pack"
    target.mkdir()
    assert (
        init.main(
            [
                "--target",
                str(target),
                "--agent",
                "all",
                "--profile",
                "1",
                "--packs",
                "data-engineering",
            ]
        )
        == 0
    )
    assert all(c.ok for c in doctor.run_checks(runner=FakeRunner(), which=only_uv, root=target))

    (target / ".claude" / "skills" / "medallion-lakeflow" / "SKILL.md").unlink()
    checks = by_name(doctor.run_checks(runner=FakeRunner(), which=only_uv, root=target))
    assert not checks["pack:data-engineering"].ok
    assert ".claude/skills/medallion-lakeflow/SKILL.md" in checks["pack:data-engineering"].detail
