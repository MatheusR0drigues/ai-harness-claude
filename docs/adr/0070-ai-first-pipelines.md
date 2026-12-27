# ADR-0070: Skill `ai-first-pipelines` e Sensor Estático `check_ai_query_guard.py`

- Date: 2026-12-27
- Status: Accepted (complementa [ADR-0014](0014-tamper-detection-baseline.md) e [ADR-0067](0067-explainer-video-skill.md))

## Context

O ecossistema `ai-harness` já dispõe de skills especializadas para modelagem Medallion (`medallion-lakeflow`), sintonia física Spark/Delta (`spark-delta-optimization`), contratos ODCS (`data-contracts-odcs`), detecção de schema drift (`schema-drift-gatekeeper`), CI/CD de dados (`dataops-ci-cd`) e controle de filas (`etl-queue-wip`), mas ainda carece de um contrato normativo unificado e de controles determinísticos para **Pipelines AI-First**.

Essa lacuna abrange duas dimensões complementares:

- **Dimensão A (*Agent-Operable Data Pipelines*):** arquitetura com separação estrita entre núcleo funcional puro (*Functional Core*) e casca imperativa (*Imperative Shell*), contratos tipados explícitos nas fronteiras (proibindo `inferSchema=True` e `SELECT *`) e Troféu de Testes de Dados em `4` camadas determinísticas, permitindo que agentes modifiquem e verifiquem pipelines localmente a `US$ 0,00` e sem dados reais com PII.
- **Dimensão B (Estágios de IA/LLM em Lakehouse Databricks e FinOps):** estágios SQL e PySpark que utilizam funções nativas Databricks (`ai_mask`, `ai_classify`, `ai_extract`, `ai_summarize`, `ai_translate`, `ai_parse_document`, `ai_sentiment`) ou `ai_query` com *Mosaic AI Batch Inference*, nos quais chamadas desprotegidas ou reprocessamentos de tabela inteira multiplicam o consumo de tokens e podem corromper publicações sem quarentena segura, invariante de conservação, *Pre-Flight Budget Gate* fail-closed e salvaguardas `OWASP LLM01/LLM02/LLM05/LLM10` e `ASI02`/`ASI03`.

Além disso, a entrega ocorre como **Frente 3 de 4** em evolução paralela orquestrada na branch `feat/ai-first-pipelines`, exigindo fronteira explícita anti-conflito com as Frentes 1, 2 e 4 e com a sincronização global de release.

## Decision

1. **Criação da skill standalone `plugin/skills/ai-first-pipelines/` (`100%` Markdown, `0` `.py`):**
   - Criar `plugin/skills/ai-first-pipelines/SKILL.md` (`<= 150` linhas, front matter YAML plano) acompanhado de `3` referências modulares em `plugin/skills/ai-first-pipelines/references/` (`agent-operable-architecture.md`, `databricks-ai-query-and-wap.md` e `finops-quarantine-and-security.md`), mantendo exatamente `0` arquivos `.py` internos em conformidade com `scripts/harness/check_structure.py`.
   - Unificar no roteador normativo as Dimensões A e B, as `4` alavancas FinOps (idempotência criptográfica SHA-256 com `_input_hash`/`_prompt_version`/`_model_id`, disjuntor financeiro pré-voo *fail-closed*, contenção por registro/ambiente/roteamento e conservação `count(entrada_delta) == count(validos_schema) + count(quarentena_ia)` com *Write-Audit-Publish* e *circuit breaker* de canário) e os controles `OWASP LLM/ASI`, declarando roteamento explícito de fronteiras sem sobrepor as `6` skills de dados existentes.

2. **Registro mínimo `[skills.ai-first-pipelines]` em `harness/catalog.toml` e sincronização global diferida:**
   - Adicionar exclusivamente o bloco mínimo `[skills.ai-first-pipelines]` em `harness/catalog.toml` com `regime = "standalone"`, `min_profile = 2`, `composes_with` apontando para as `6` skills de dados e `tags`, **sem** `detect_hints` amplos (seguindo o precedente da [ADR-0067](0067-explainer-video-skill.md)) para preservar integridade referencial no gate `structure` sem gerar recomendações espúrias no `cli.py init --recommend`.
   - Diferir integralmente para a onda de integração do orquestrador a sincronização de contadores globais e o bump SemVer em `README.md`, `CONTRIBUTING.md`, `docs/CATALOG.md`, `plugin/plugin.json`, `CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `scripts/harness/doctor.py` e `tools/export_claude.py`.

3. **Novo sensor estático leve `stdlib-only` em `scripts/harness/check_ai_query_guard.py`:**
   - Implementar em Python `>= 3.11` (`0` dependências de terceiros, compatível com `pyright` estrito e `ruff`) o verificador `scripts/harness/check_ai_query_guard.py`, apoiado por suíte unitária determinística em `tests/harness/test_check_ai_query_guard.py` (com `tmp_path`, `0` rede, `0` `sleep`, `0` `skip`), além de `tests/harness/test_ai_first_pipelines_skill.py` para contrato da skill.
   - O sensor combina lexer SQL em passagem única e parser `ast`/`tokenize` para `.py` a fim de detectar chamadas reais de `ai_query(` com zero falsos positivos em comentários (`--`, `/* ... */`, `#`), docstrings, literais inertes e diretórios ignorados, acusando `missing-fail-on-error`, `missing-output-control` e `missing-incremental-guard` no formato `arquivo:linha: [regra] motivo` e respeitando o marcador auditável `ai-query-guard: allow`.
   - Manter `scripts/harness/check_ai_query_guard.py` posicionado fora de `harness/packs/databricks/` nesta branch para isolamento anti-conflito com a Frente 2, expondo CLI estável (`[--root <dir>] [--exclude <prefix> ...] [paths...]`) pronta para acoplamento ao pack `databricks` na onda de integração.

4. **Atualização humana exclusiva de `harness/baseline.json` (`WAITING_HUMAN`, [ADR-0014](0014-tamper-detection-baseline.md)):**
   - A criação de `scripts/harness/check_ai_query_guard.py` adiciona um módulo monitorado por `scripts/harness/check_tamper.py` sob `scripts/harness/*.py`.
   - Em conformidade estrita com a [ADR-0014](0014-tamper-detection-baseline.md) e com o controle `OWASP ASI03`, agentes **não** editam `harness/baseline.json`: após revisar o código do sensor e esta ADR, somente o mantenedor humano executa `uv run python scripts/harness/check_tamper.py --update` (`WAITING_HUMAN`) antes de liberar o gate `controls`.

## Consequences

- **Benefícios:** equipes e agentes passam a contar com um contrato único e verificável para pipelines *Agent-Operable* e inferência em lote Databricks (`ai_query` / *Batch Inference*), bloqueando estaticamente chamadas desprotegidas contra falhas de endpoint, explosão de saída e varredura sem contenção incremental.
- **Contrapartidas operacionais:** durante o desenvolvimento isolado na branch `feat/ai-first-pipelines`, verificações globais de contagem de catálogo e SemVer permanecem reservadas à onda de integração, e a inclusão de `scripts/harness/check_ai_query_guard.py` exige parada explícita `WAITING_HUMAN` para refresh humano de `harness/baseline.json`.
- **Fronteira anti-conflito:** esta frente mantém `0` edições nas `8` skills existentes da Frente 2, em `harness/packs/databricks/`, em arquivos das Frentes 1 e 4, nos artefatos de contagem global/SemVer e nas superfícies privilegiadas (`scripts/harness/cli.py`, `.agents/hooks.json` e `harness/core.toml`).
