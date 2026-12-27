"""Testes de contrato, catálogo, FinOps e segurança para a skill ai-first-pipelines."""

from __future__ import annotations

import re
from pathlib import Path

import check_structure
import config

REPO_ROOT = config.REPO_ROOT
PLUGIN_DIR = REPO_ROOT / "plugin"
SKILL_DIR = PLUGIN_DIR / "skills" / "ai-first-pipelines"
SKILL_MD = SKILL_DIR / "SKILL.md"
ARCH_MD = SKILL_DIR / "references" / "agent-operable-architecture.md"
DATABRICKS_MD = SKILL_DIR / "references" / "databricks-ai-query-and-wap.md"
FINOPS_MD = SKILL_DIR / "references" / "finops-quarantine-and-security.md"
ALL_SKILL_DOCS = (SKILL_MD, ARCH_MD, DATABRICKS_MD, FINOPS_MD)
DATA_SKILLS = (
    "medallion-lakeflow",
    "spark-delta-optimization",
    "data-contracts-odcs",
    "schema-drift-gatekeeper",
    "dataops-ci-cd",
    "etl-queue-wip",
)


def _read_doc(path: Path) -> str:
    assert path.is_file(), f"missing skill document: {path}"
    return path.read_text(encoding="utf-8")


def _combined_docs() -> str:
    return "\n".join(_read_doc(path) for path in ALL_SKILL_DOCS)


def test_ai_first_pipelines_layout_links_and_frontmatter() -> None:
    skill_text = _read_doc(SKILL_MD)
    assert ARCH_MD.is_file(), "missing references/agent-operable-architecture.md"
    assert DATABRICKS_MD.is_file(), "missing references/databricks-ai-query-and-wap.md"
    assert FINOPS_MD.is_file(), "missing references/finops-quarantine-and-security.md"
    assert list(SKILL_DIR.rglob("*.py")) == []

    assert check_structure.check_skill_folder(SKILL_DIR, REPO_ROOT) == []
    assert len(skill_text.splitlines()) <= 150

    meta = check_structure.parse_front_matter(skill_text)
    assert meta is not None
    assert meta.get("name") == "ai-first-pipelines"
    description = meta.get("description", "")
    assert 30 <= len(description) <= 1024

    for rel_ref in (
        "./references/agent-operable-architecture.md",
        "./references/databricks-ai-query-and-wap.md",
        "./references/finops-quarantine-and-security.md",
    ):
        assert rel_ref in skill_text, f"SKILL.md must reference {rel_ref}"

    plugin_root = PLUGIN_DIR.resolve()
    for doc in ALL_SKILL_DOCS:
        content = _read_doc(doc)
        for raw_target in check_structure.MD_LINK_REF.findall(content):
            target = raw_target.split("#", 1)[0].rstrip(".,:;")
            if (
                not target
                or "://" in target
                or target.startswith(("mailto:", "tel:"))
                or "..." in raw_target
            ):
                continue
            assert not target.startswith("/"), f"{doc.name}: absolute link `{raw_target}` forbidden"
            resolved = (doc.parent / target).resolve()
            assert resolved.is_relative_to(plugin_root), (
                f"{doc.name}: link `{raw_target}` escapes plugin/"
            )
            assert resolved.exists(), f"{doc.name}: broken link `{raw_target}`"


def test_ai_first_pipelines_hygiene_and_no_leaks() -> None:
    forbidden_tokens = (
        "{{",
        ".claude",
        ".kiro",
        ".codex",
        ".gemini",
        "claude",
        "send_message",
        ".claude/",
    )
    for doc in ALL_SKILL_DOCS:
        content = _read_doc(doc)
        lowered = content.lower()
        for token in forbidden_tokens:
            assert token.lower() not in lowered, f"{doc.name} leaked `{token}`"
        for line_no, line in enumerate(content.splitlines(), start=1):
            leaks = check_structure.find_line_leaks(line)
            assert leaks == [], f"{doc.name}:{line_no} leaked {leaks}"


def test_ai_first_pipelines_boundary_routing_for_data_skills() -> None:
    skill_text = _read_doc(SKILL_MD)
    for skill_name in DATA_SKILLS:
        assert skill_name in skill_text, f"SKILL.md missing boundary routing for `{skill_name}`"

    assert re.search(r"dimens[aã]o\s*a|agent-operable", skill_text, flags=re.IGNORECASE)
    assert re.search(r"dimens[aã]o\s*b|ai_query|batch inference", skill_text, flags=re.IGNORECASE)


def test_dimension_a_agent_operable_architecture_and_test_trophy() -> None:
    combined = f"{_read_doc(SKILL_MD)}\n{_read_doc(ARCH_MD)}"

    for token in (
        "Functional Core",
        "Imperative Shell",
        "StructType",
        "Pydantic",
        "Pandera",
        "ODCS",
        "inferSchema=True",
        "SELECT *",
        "data diff",
        "US$ 0,00",
    ):
        assert token.lower() in combined.lower(), f"Dimension A docs missing `{token}`"

    assert re.search(
        r"(?:proib\w*|vedad\w*|nunca)[\s\S]{0,120}inferschema\s*=\s*true",
        combined,
        flags=re.IGNORECASE,
    ), "Dimension A docs must forbid inferSchema=True"
    assert re.search(
        r"(?:proib\w*|vedad\w*|nunca)[\s\S]{0,120}select\s*\*",
        combined,
        flags=re.IGNORECASE,
    ), "Dimension A docs must forbid SELECT *"
    assert re.search(
        r"trof[eé]u\s+de\s+testes\s+de\s+dados.*4\s+camadas|4\s+camadas",
        combined,
        flags=re.IGNORECASE,
    ), "Dimension A docs must specify the 4-layer Data Testing Trophy"
    assert re.search(r"\bAST\b", combined)
    assert re.search(r"property-based", combined, flags=re.IGNORECASE)
    assert re.search(r"clone\s+isolado", combined, flags=re.IGNORECASE)


def test_dimension_b_databricks_ai_query_wap_and_lineage() -> None:
    combined = f"{_read_doc(SKILL_MD)}\n{_read_doc(DATABRICKS_MD)}"

    for token in (
        "docs.databricks.com",
        "ai_mask",
        "ai_classify",
        "ai_extract",
        "ai_summarize",
        "ai_translate",
        "ai_parse_document",
        "ai_sentiment",
        "ai_query",
        "endpoint",
        "request",
        "returnType",
        "modelParameters",
        "named_struct",
        "responseFormat",
        "15.3",
        "15.4",
        "response",
        "errorMessage",
        "Write-Audit-Publish",
        "RESTORE TABLE",
        "TO VERSION AS OF",
        "_input_hash",
        "_prompt_version",
        "_model_id",
        "_processed_at",
        "_batch_id",
        "system.billing.usage",
        "MODEL_SERVING",
        "BATCH_INFERENCE",
    ):
        assert token in combined, f"Dimension B docs missing `{token}`"

    assert re.search(r"failOnError\s*=>\s*false", combined), (
        "Dimension B docs must anchor `failOnError => false`"
    )
    assert re.search(
        r"(?:proib\w*|vedad\w*|nunca)[\s\S]{0,120}micro-?batching",
        combined,
        flags=re.IGNORECASE,
    ), "Dimension B docs must forbid manual Python micro-batching"


def test_finops_idempotency_preflight_budget_and_containment() -> None:
    combined = _combined_docs()

    for token in (
        "SHA-256",
        "_input_hash",
        "_prompt_version",
        "_model_id",
        "LEFT ANTI JOIN",
        "MERGE",
        "US$ 0,00",
        "Pre-Flight Budget Gate",
        "fail-closed",
        "max_rows_per_run",
        "max_batch_budget_usd",
        "tokens_saida_maximos",
        "max_tokens",
        "max_input_chars",
        '"strict": true',
        "LIMIT",
        "system.ai.",
        "Pay-Per-Token",
        "Provisioned Throughput",
    ):
        assert token in combined, f"FinOps docs missing `{token}`"

    assert re.search(
        r"MOD\s*\(\s*ABS\s*\(\s*HASH\s*\(|amostragem\s+determin[ií]stica\s+por\s+hash",
        combined,
        flags=re.IGNORECASE,
    ), "FinOps docs must document deterministic hash sampling for dev"
    assert re.search(
        r"fakes?[\s\S]{0,80}em\s+mem[oó]ria[\s\S]{0,80}US\$\s*0,00",
        combined,
        flags=re.IGNORECASE,
    ), "FinOps docs must require US$ 0,00 in-memory fakes in CI"
    finops_doc = _read_doc(FINOPS_MD)
    preflight_section = re.search(
        r"##[^\n]*Pre-Flight\s+Budget\s+Gate[^\n]*\n([\s\S]*?)(?:\n##\s|\Z)",
        finops_doc,
        flags=re.IGNORECASE,
    )
    assert preflight_section is not None, "FINOPS_MD must define a Pre-Flight Budget Gate section"
    assert re.search(
        r"(?:ausente[^\n]{0,80}nulo[^\n]{0,80}<=?\s*0[^\n]{0,120}fail-closed"
        r"|fail-closed[^\n]{0,120}(?:ausente|nulo|<=?\s*0))",
        preflight_section.group(1),
        flags=re.IGNORECASE,
    ), "Pre-Flight Budget Gate must fail-closed on missing/null/<= 0 controls"


def test_conservation_quarantine_retries_and_canary_circuit_breaker() -> None:
    combined = _combined_docs()

    for token in (
        "count(entrada_delta) == count(validos_schema) + count(quarentena_ia)",
        "quarentena_ia",
        "LGPD",
        "ACL",
        "429",
        "503",
        "max_quarantine_rate",
        "0.05",
        "5%",
    ):
        assert token in combined, f"Reliability docs missing `{token}`"

    assert re.search(
        r"0\s+retentativas|0\s+retries",
        combined,
        flags=re.IGNORECASE,
    ), "Docs must require 0 retries on schema/domain error"
    assert re.search(
        r"<=?\s*3\s+(?:retentativas|retries)|teto\s+(?:m[aá]ximo\s+)?(?:de\s+)?`?<=?\s*3`?",
        combined,
        flags=re.IGNORECASE,
    ), "Docs must cap transient retries at <= 3"
    assert re.search(r"backoff\s+exponencial", combined, flags=re.IGNORECASE)
    assert re.search(r"circuit\s+breaker", combined, flags=re.IGNORECASE)


def test_owasp_llm_and_asi_security_controls() -> None:
    combined = _combined_docs()

    for token in (
        "LLM01",
        "LLM02",
        "LLM05",
        "LLM10",
        "ASI02",
        "dbutils.secrets",
        "OIDC",
        "eval",
        "exec",
    ):
        assert token in combined, f"OWASP security docs missing `{token}`"

    assert re.search(r"delimitador", combined, flags=re.IGNORECASE), (
        "Docs must require delimiters separating prompt instructions and untrusted row data"
    )
    assert re.search(
        r"(?:proib\w*|nunca|vedad\w*)[\s\S]{0,140}(?:SQL\s+din[aâ]mico|eval|exec)",
        combined,
        flags=re.IGNORECASE,
    ), "Docs must forbid interpolating model output into dynamic SQL, eval or exec"


def test_ai_first_pipelines_catalog_entry() -> None:
    catalog = config.load_catalog(REPO_ROOT)
    assert "ai-first-pipelines" in catalog.skills
    entry = catalog.skills["ai-first-pipelines"]
    assert entry.regime == "standalone"
    assert entry.min_profile == 2
    assert entry.detect_hints == ()
    for skill_name in DATA_SKILLS:
        assert skill_name in entry.composes_with, f"catalog composes_with missing `{skill_name}`"
