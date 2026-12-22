"""The canonical README tracks the kit: every pack, every required guard and the kit version.

The Claude and OpenBot READMEs are derived from this file by the exporters, so a stale canonical
README propagates to every variant.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_lists_every_pack() -> None:
    packs = sorted(p.name for p in (ROOT / "harness" / "packs").iterdir() if p.is_dir())
    assert packs
    missing = [name for name in packs if f"| `{name}` |" not in README]
    assert not missing, f"README.md packs table misses: {missing}"


def test_readme_lists_every_required_guard() -> None:
    core = tomllib.loads((ROOT / "harness" / "core.toml").read_text(encoding="utf-8"))
    guards: list[str] = core["controls"]["required_guards"]
    missing = [name for name in guards if f"`{name}`" not in README]
    assert not missing, f"README.md guard list misses: {missing}"


def test_readme_states_kit_version() -> None:
    doctor = (ROOT / "scripts" / "harness" / "doctor.py").read_text(encoding="utf-8")
    match = re.search(r'^KIT_VERSION = "([^"]+)"', doctor, re.MULTILINE)
    assert match
    assert f"**{match.group(1)}**" in README


def test_docs_catalog_md_stays_in_sync_with_catalog_toml() -> None:
    catalog_doc_path = ROOT / "docs" / "CATALOG.md"
    assert catalog_doc_path.is_file(), "missing docs/CATALOG.md"
    catalog_doc = catalog_doc_path.read_text(encoding="utf-8")

    cat = config.load_catalog(ROOT)
    for level in sorted(cat.profiles):
        profile = cat.profiles[level]
        assert profile.name in catalog_doc, f"docs/CATALOG.md misses profile `{profile.name}`"

    for pack_name in sorted(cat.packs):
        assert f"`{pack_name}`" in catalog_doc, f"docs/CATALOG.md misses pack `{pack_name}`"

    for slug in sorted(cat.skills):
        entry = cat.skills[slug]
        assert f"`{slug}`" in catalog_doc, f"docs/CATALOG.md misses skill `{slug}`"
        assert entry.regime in catalog_doc, (
            f"docs/CATALOG.md misses regime `{entry.regime}` for `{slug}`"
        )


def test_catalog_skill_counts_and_web_ui_sync() -> None:
    plugin_manifest = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert "Claude Code" in plugin_manifest["description"]

    catalog_doc = (ROOT / "docs" / "CATALOG.md").read_text(encoding="utf-8")
    assert "## Skills do Catálogo (`49` em `plugin/skills/`)" in catalog_doc
    assert "### Regime `constellation` (`24`, vinculadas a packs)" in catalog_doc
    assert "### Regime `standalone` (`15`, avulsas via `--skills`)" in catalog_doc

    web_ui_catalog_row = next(
        (line for line in catalog_doc.splitlines() if line.startswith("| `web-ui` |")), ""
    )
    assert "`frontend-visual-craft`" in web_ui_catalog_row

    fvc_row = next(
        (
            line
            for line in catalog_doc.splitlines()
            if line.startswith("| `frontend-visual-craft` |")
        ),
        "",
    )
    assert "`constellation`" in fvc_row
    assert "`web-ui`" in fvc_row
    for composed in (
        "`dtcg-design-tokens`",
        "`dataviz-accessibility-darkmode`",
        "`verify-app`",
        "`playwright-edge-synthetic`",
    ):
        assert composed in fvc_row, f"docs/CATALOG.md frontend-visual-craft misses {composed}"

    dtcg_row = next(
        (line for line in catalog_doc.splitlines() if line.startswith("| `dtcg-design-tokens` |")),
        "",
    )
    dataviz_row = next(
        (
            line
            for line in catalog_doc.splitlines()
            if line.startswith("| `dataviz-accessibility-darkmode` |")
        ),
        "",
    )
    assert "`frontend-visual-craft`" in dtcg_row
    assert "`frontend-visual-craft`" in dataviz_row

    triage_row = next(
        (
            line
            for line in catalog_doc.splitlines()
            if line.startswith("| `ecosystem-audit-triage` | `standalone`")
        ),
        "",
    )
    delivery_row = next(
        (
            line
            for line in catalog_doc.splitlines()
            if line.startswith("| `ecosystem-delivery-orchestrator` | `standalone`")
        ),
        "",
    )
    cross_repo_row = next(
        (line for line in catalog_doc.splitlines() if line.startswith("| `cross-repo-handoff` |")),
        "",
    )
    assert "`ecosystem-delivery-orchestrator`" in triage_row
    assert "`ecosystem-audit-triage`" in delivery_row
    assert "`ecosystem-audit-triage`" in cross_repo_row
    assert "`ecosystem-delivery-orchestrator`" in cross_repo_row

    ext_req_section = catalog_doc.split("### Pré-requisitos Externos Declarados", 1)[1].split(
        "### Regime `meta`", 1
    )[0]
    for skill_name in ("ecosystem-audit-triage", "ecosystem-delivery-orchestrator"):
        req_row = next(
            (
                line
                for line in ext_req_section.splitlines()
                if line.startswith(f"| `{skill_name}` |")
            ),
            "",
        )
        assert "`gh (opcional)`" in req_row
        assert "`terraform (opcional)`" in req_row

    assert "49 skills" in README
    assert "plugin/skills/` (49)" in README
    web_ui_readme_row = next(
        (line for line in README.splitlines() if line.startswith("| `web-ui` |")), ""
    )
    assert "`frontend-visual-craft`" in web_ui_readme_row

    setup_skill = (ROOT / "plugin" / "skills" / "harness-setup" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    web_ui_setup_row = next(
        (line for line in setup_skill.splitlines() if line.startswith("| `web-ui` |")), ""
    )
    assert "3 skills" in web_ui_setup_row
    assert "`frontend-visual-craft`" in web_ui_setup_row


def test_readme_and_install_guide_document_dotdir_consumer_and_source_layout() -> None:
    """Requisito 10.2: README and INSTALL_WITH_AGENT document `.harness/` vs source."""
    for expected in (
        "<alvo>/.harness/",
        "<alvo>/.harness/config.toml",
        "<alvo>/.harness/core.toml",
        "<alvo>/.harness/baseline.json",
        "<alvo>/.harness/runtime/",
        "python .harness/runtime/doctor.py",
        "python .harness/runtime/verify.py",
        "`scripts/harness/`",
    ):
        assert expected in README, f"README.md missing {expected}"

    install_guide = (ROOT / "INSTALL_WITH_AGENT.md").read_text(encoding="utf-8")
    for expected in (
        "<caminho-do-ai-harness-claude>/scripts/harness/cli.py init",
        "cli.py init --recommend --target <repo> --json",
        "python .harness/runtime/doctor.py",
        "python .harness/runtime/verify.py",
        ".harness/config.toml",
    ):
        assert expected in install_guide, f"INSTALL_WITH_AGENT.md missing {expected}"


def test_catalog_skill_counts_and_five_core_agents_sync() -> None:
    """Requisito 7.2: manifestos e docs sincronizados com 49 skills e 5 subagentes core."""
    retired = (
        "azure-architect",
        "claude-architect",
        "databricks-architect",
        "github-architect",
        "powerbi-architect",
    )
    core_agents = ("researcher", "planner", "implementer", "code-reviewer", "security-auditor")

    plugin_manifest = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert "Claude Code" in plugin_manifest["description"]
    assert "5 subagentes nativos" in plugin_manifest["description"]

    plugin_agents_md = (ROOT / "plugin" / "rules" / "CLAUDE.md").read_text(encoding="utf-8")
    assert len(plugin_agents_md.splitlines()) <= 200
    for agent_name in core_agents:
        assert agent_name in plugin_agents_md
    for name in retired:
        assert name not in plugin_agents_md

    assert "5 subagentes" in README
    assert "plugin/agents/` (5)" in README
    for name in retired:
        assert name not in README

    catalog_doc = (ROOT / "docs" / "CATALOG.md").read_text(encoding="utf-8")
    assert "## Skills do Catálogo (`49` em `plugin/skills/`)" in catalog_doc
    assert "### Regime `constellation` (`24`, vinculadas a packs)" in catalog_doc
    assert "### Regime `standalone` (`15`, avulsas via `--skills`)" in catalog_doc
    assert "`5` subagentes core" in catalog_doc
    for name in retired:
        assert name not in catalog_doc

    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "49 skills" in contributing
    assert "5 subagentes" in contributing
    assert "GLOBAL_AGENT_NAMES caso adicione" not in contributing
    for name in retired:
        assert name not in contributing
