"""Testes de contrato, catálogo, FinOps e estrutura da skill code-gardening."""

from __future__ import annotations

import re

import check_structure
import config

REPO_ROOT = config.REPO_ROOT
SKILL_DIR = REPO_ROOT / "plugin" / "skills" / "code-gardening"
SKILL_MD = SKILL_DIR / "SKILL.md"
REF_MD = SKILL_DIR / "references" / "ci-finops-and-ratchet.md"


def _combined_docs() -> str:
    return "\n".join(
        (
            SKILL_MD.read_text(encoding="utf-8"),
            REF_MD.read_text(encoding="utf-8"),
        )
    )


def test_skill_front_matter_line_limit_and_zero_python_files() -> None:
    assert SKILL_MD.is_file(), "missing plugin/skills/code-gardening/SKILL.md"
    assert REF_MD.is_file(), (
        "missing plugin/skills/code-gardening/references/ci-finops-and-ratchet.md"
    )
    assert list(SKILL_DIR.rglob("*.py")) == []

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    assert len(skill_text.splitlines()) <= 200
    meta = check_structure.parse_front_matter(skill_text)
    assert meta is not None
    assert meta.get("name") == "code-gardening"
    description = meta.get("description", "")
    assert 30 <= len(description) <= 1024
    assert check_structure.check_skill_folder(SKILL_DIR, REPO_ROOT) == []
    assert "references/ci-finops-and-ratchet.md" in skill_text

    for path in sorted(p for p in SKILL_DIR.rglob("*") if p.is_file()):
        content = path.read_text(encoding="utf-8")
        assert check_structure.LEAK_TERMS.findall(content) == [], f"{path.name} contains LEAK_TERMS"
        for line_no, line in enumerate(content.splitlines(), start=1):
            leaks = check_structure.find_line_leaks(line)
            assert leaks == [], f"{path.name}:{line_no} leaked {leaks}"


def test_skill_documents_five_zones_four_phases_reproduce_first_and_ratchet() -> None:
    combined = _combined_docs()
    lowered = combined.lower()

    assert "safe outputs" in lowered
    for zone in ("Zona 0", "Zona 1", "Zona 2", "Zona 3", "Zona 4"):
        assert zone in combined, f"code-gardening docs missing `{zone}`"

    for phase in ("Fase 0", "Fase 1", "Fase 2", "Fase 3"):
        assert phase in combined, f"code-gardening docs missing `{phase}`"

    assert "reproduce-first" in lowered
    assert re.search(
        r"reprodu[cç][aã]o.*antes\s+de\s+qualquer\s+edi[cç][aã]o",
        lowered,
    ), "Reproduce-First must require verifiable reproduction before edits"

    assert "ciclo ratchet" in lowered
    assert re.search(r">=\s*2`?\s*revis[õo]es", combined)
    assert "stdlib-only" in lowered
    assert re.search(
        r"removid[ao].*prosa|remover.*prosa|remo[cç][aã]o\s+da\s+prosa",
        lowered,
    ), "Ciclo Ratchet must document removing redundant prose after promotion"


def test_finops_governance_limits_explicitly_enforced() -> None:
    combined = _combined_docs()
    lowered = combined.lower()

    assert "opt-in" in lowered
    assert "US$ 0,00" in combined
    assert "zero-audit skip" in lowered
    assert re.search(r"`?7`?\s*dias", combined)
    assert "git rev-list --count" in combined
    assert re.search(r"timeout-minutes\s*<=?\s*15", combined)
    assert "--max-turns" in combined
    assert "--max-budget-usd" in combined
    assert "maintenance-only mode" in lowered
    assert re.search(r"`?5`?\s*draft\s*prs", lowered)
    assert re.search(r"`?1`?\s*issue\s*semanal", lowered)
    assert re.search(r"`?<=?\s*4`?\s*arquivos", lowered)
    assert re.search(r"`?<\s*100`?\s*linhas", lowered)
    assert re.search(r"`?0`?\s*\*?auto-merge\*?", lowered)

    for protected in (".github/", "CLAUDE.md", "harness/core.toml", ".harness/", "tests/**"):
        assert protected in combined, f"code-gardening docs missing protected surface `{protected}`"


def test_catalog_entry_and_check_structure_clean() -> None:
    cat = config.load_catalog(REPO_ROOT)
    assert "code-gardening" in cat.skills
    entry = cat.skills["code-gardening"]
    assert entry.regime == "standalone"
    assert entry.min_profile == 2
    assert {"write-tests", "fix-bug", "review", "pipeline-ci-cd"} <= set(entry.composes_with)
    assert entry.detect_hints == ()

    assert check_structure.check_catalog(REPO_ROOT) == []
    assert check_structure.check_plugin(REPO_ROOT) == []


def test_skill_documents_health_metrics_contract_and_orchestrator_neutrality() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    combined = _combined_docs()
    lowered = combined.lower()

    assert len(skill_text.splitlines()) <= 200
    assert list(SKILL_DIR.rglob("*.py")) == []

    assert ".harness/runtime/health_metrics.py" in combined
    for flag in (
        "--format json",
        "--zero-audit-skip",
        "--check-baseline",
        "--fail-on-expired-waiver",
        "--sensor-report",
    ):
        assert flag in combined, f"code-gardening docs missing `{flag}`"

    assert "v1.0" in combined
    assert "llm01" in lowered
    assert "texto livre" in lowered
    assert "[gardening]" in combined
    assert "[gardening.baseline]" in combined
    for key in ("max_waivers", "max_suppressions", "max_boundary_exceptions"):
        assert key in combined, f"code-gardening docs missing `{key}`"

    for path in sorted(p for p in SKILL_DIR.rglob("*") if p.is_file()):
        content = path.read_text(encoding="utf-8")
        assert check_structure.LEAK_TERMS.findall(content) == [], f"{path.name} contains LEAK_TERMS"
        assert "openbot" not in content.lower(), f"{path.name} must remain orchestrator-neutral"
