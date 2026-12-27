---
name: ai-first-pipelines
description: "Arquitetura Agent-Operable e estágios de IA/LLM em lote no Databricks Lakehouse (ai_query, funções nativas, WAP, FinOps, quarentena LGPD e OWASP LLM/ASI). Use ao projetar ou revisar pipelines de dados testáveis por agentes e inferência batch segura. Delegue Medallion/Lakeflow (medallion-lakeflow), tuning físico Spark/Delta (spark-delta-optimization), ODCS (data-contracts-odcs), schema drift (schema-drift-gatekeeper), DABs/CI (dataops-ci-cd) e filas/streaming (etl-queue-wip)."
---

# Pipelines AI-First (`ai-first-pipelines`)

Diretriz normativa para construir pipelines de dados operáveis por agentes (**Dimensão A**) com estágios de IA/LLM em lote no Databricks Lakehouse (**Dimensão B**), governança FinOps *fail-closed* e segurança OWASP.

## Quando Usar e Fronteiras com Outras Skills

Use esta skill quando o pipeline envolver transformação PySpark/SQL estruturada para verificação autônoma por agentes ou qualquer estágio com `ai_query`, funções `ai_*` nativas ou *Mosaic AI Batch Inference*.

| Demanda | Delegar para | Fronteira |
| :--- | :--- | :--- |
| Modelagem Bronze/Silver/Gold, Lakeflow e SCD Tipo 2 | `medallion-lakeflow` | Esta skill cobre arquitetura *Agent-Operable* e estágios LLM. |
| Tuning físico Spark/Delta (shuffle, skew, Liquid Clustering) | `spark-delta-optimization` | Esta skill exige consulta única (sem micro-batching Python). |
| Autoria completa de manifestos ODCS YAML e SLAs | `data-contracts-odcs` | Esta skill exige contratos tipados nas fronteiras do estágio. |
| Governança e evolução de schema drift corporativo | `schema-drift-gatekeeper` | Esta skill valida estritamente o contrato de saída de `ai_query`. |
| Empacotamento DABs (`databricks.yml`), workflows e PBIP | `dataops-ci-cd` | Esta skill define WAP de estágio LLM com quarentena e conservação. |
| Controle de WIP, backpressure e filas de streaming | `etl-queue-wip` | Esta skill cobre inferência batch Lakehouse, não filas contínuas. |

## Dimensão A: Pipelines *Agent-Operable*

1. **Separação *Functional Core / Imperative Shell*:**
   - **Núcleo Funcional:** funções puras e determinísticas sobre `DataFrame`/`StructType` e modelos Pydantic v2 imutáveis, com `0` rede, `0` chamadas LLM e `0` `spark.table(...)`.
   - **Casca Imperativa:** orquestra I/O no Unity Catalog, *Pre-Flight Budget Gate*, execução única de `ai_query` e publicação WAP.
2. **Contratos Explícitos Tipados:** declare `StructType`, Pydantic v2, Pandera ou ODCS nas fronteiras. É **proibido** usar `inferSchema=True` e `SELECT *` em estágios produtivos.
3. **Troféu de Testes de Dados em 4 Camadas:**
   - Camada 1: análise estática/AST (`ruff`, `pyright`, `check_ai_query_guard.py`).
   - Camada 2: testes unitários e *property-based* em memória com fakes a `US$ 0,00` e `0` rede.
   - Camada 3: validação de compatibilidade de contratos (`StructType`, Pydantic/Pandera/ODCS).
   - Camada 4: *data diff* em clone isolado (`SHALLOW`/`DEEP CLONE`) antes da publicação.

Detalhes e exemplos completos em [Arquitetura Agent-Operable e Troféu de Testes](./references/agent-operable-architecture.md).

## Dimensão B: Estágios IA/LLM em Lakehouse Databricks

1. **Funções Nativas Primeiro:** priorize `ai_mask`, `ai_classify`, `ai_extract`, `ai_summarize`, `ai_translate`, `ai_parse_document` e `ai_sentiment`; use `ai_query` apenas quando exigirem esquema customizado, raciocínio composto ou endpoint específico.
2. **Contrato Oficial de `ai_query`:**
   - Use argumentos nomeados (`endpoint`, `request`, `returnType`) com **`failOnError => false`** obrigatório.
   - Fixe `modelParameters => named_struct('max_tokens', <const>, 'temperature', 0.0)` (DBR `>= 15.3`) e `responseFormat` estrito (DBR `>= 15.4 LTS`).
   - Desempacote sempre `(response, errorMessage)` para rotear falhas sem descartar erros.
   - É **proibido fazer micro-batching manual em Python**: submeta uma única consulta paralelizável.
3. **WAP, Rollback e Linhagem:**
   - Grave as `5` colunas mínimas: `_input_hash`, `_prompt_version`, `_model_id`, `_processed_at` (UTC) e `_batch_id`.
   - Execute *Write-Audit-Publish* (WAP); reverta regressões com `RESTORE TABLE ... TO VERSION AS OF <n>`.
   - Audite DBUs de `MODEL_SERVING` e `BATCH_INFERENCE` em `system.billing.usage`.

Sintaxe completa e SQL de auditoria em [Databricks `ai_query`, Funções Nativas e WAP](./references/databricks-ai-query-and-wap.md).

## FinOps (4 Alavancas), Quarentena e Segurança OWASP

1. **Idempotência Criptográfica:** materializar `_input_hash` (SHA-256), `_prompt_version` e `_model_id` e filtrar deltas com `LEFT ANTI JOIN` ou `MERGE` (reexecução sem mudança gera `0` linhas e `US$ 0,00`).
2. ***Pre-Flight Budget Gate* (*fail-closed*):** calcular `novas_linhas`, `tokens_entrada_estimados`, `tokens_saida_maximos` e `custo_estimado_usd`; abortar com `0` chamadas se parâmetro faltar, for `<= 0` ou exceder `max_rows_per_run` / `max_batch_budget_usd`.
3. **Contenção e Roteamento:** truncar entradas (`max_input_chars`), fixar `max_tokens` e `"strict": true`, exigir `LIMIT` ou amostragem determinística por hash em `dev`, rodar testes de CI com fakes em memória a `US$ 0,00` e escalar *Pay-Per-Token* para *Provisioned Throughput* apenas com evidência canário.
4. **Conservação, Quarentena e *Circuit Breaker*:**
   - Verificar antes do `Publish`: `count(entrada_delta) == count(validos_schema) + count(quarentena_ia)`.
   - `quarentena_ia` herda ACLs e retenção **LGPD** da origem com `0` PII em logs; aplicar `0` retries para erro de schema/domínio e `<= 3` retries com backoff exponencial para HTTP `429`/`503`.
   - Acima de `canary_threshold_rows`, rodar amostra canário e abortar se `taxa_quarentena > max_quarantine_rate` (`5%` / `0.05`).
5. **Guardrails `OWASP LLM01`, `LLM02`, `LLM05`, `LLM10` e `ASI02`:** delimitar dado não confiável no prompt (`LLM01`), mascarar PII e usar `dbutils.secrets`/OIDC (`LLM02`), validar saída sem interpolar em SQL dinâmico/`eval`/`exec` (`LLM05`), conter custo (`LLM10`) e impedir ações externas pelo núcleo funcional (`ASI02`).

Fórmulas, tabelas de decisão e contrato do sensor `check_ai_query_guard.py` em [FinOps, Quarentena e Segurança OWASP](./references/finops-quarantine-and-security.md).
