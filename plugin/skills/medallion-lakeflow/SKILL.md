---
name: medallion-lakeflow
description: "Arquitetura Medallion (Bronze, Silver, Gold) e pipelines Lakeflow com Expectations, DQX v0.18, Metric Views YAML 1.1, Unity Ontology, Lakeflow Connect, LGPD com Deletion Vectors e Functional Core. Use ao projetar ou revisar pipelines Databricks/Spark em camadas e contratos Unity Catalog. Não use para otimização física de shuffle/Delta (use spark-delta-optimization) ou workflows CI/CD (use dataops-ci-cd)."
---

# Arquitetura Medallion e Pipelines Lakeflow

Padrão operacional para construir pipelines de ingestão e refino em camadas (**Bronze -> Silver -> Gold**) com rastreabilidade, reconciliação quantitativa, contratos semânticos e proteção de dados sensíveis.

## Papel das Camadas

1. **Bronze (Captura Fiel e Append-Only):**
   - Prefira **Lakeflow Connect** para ingestão CDC gerenciada antes de escrever conectores customizados; preserve o dado bruto com metadados técnicos (`_ingested_at`, `_source_file`, `_batch_id`) de forma imutável para reprocessamento idempotente.

2. **Silver (Normalização, Qualidade e Deduplicação):**
   - Tipagem explícita, padronização UTC, deduplicação determinística por chave natural + timestamp/versão, CDC e **SCD Tipo 2** (`valid_from`, `valid_to`, `is_current`).
   - Use Expectations com ação explícita (`CONSTRAINT ... EXPECT (...) ON VIOLATION DROP ROW | FAIL UPDATE` ou `@dp.expect_or_drop` / `@dp.expect_or_fail`); evite `EXPECT` sem `ON VIOLATION` ou `@dp.expect` que apenas registram métricas sem conter dados inválidos.
   - Para regras declarativas complexas, adotar **DQX** v0.18 (`DQEngine.apply_checks_and_split`) alinhado a contratos **ODCS** (*read-only*).

3. **Gold (Consumo, Metric Views e Ontologia):**
   - Modelos dimensionais (*Star Schema*), **Metric Views** YAML `1.1` (`WITH METRICS LANGUAGE YAML`, consumo via `MEASURE()`) e **Unity Ontology** vinculada a contratos ODCS, sem vazar regras ad-hoc de limpeza para o BI.

## Invariantes Obrigatórias de Qualidade e LGPD

- **Conservação de Registros:** todo estágio com roteamento de qualidade mantém `count(entrada) == count(limpos) + count(quarentena)`, sem descarte silencioso.
- **Lógica Ternária de `NULL` em SQL:** `col != 'X'` e `NOT IN (SELECT ...)` avaliam como `UNKNOWN` na presença de `NULL`; use `IS DISTINCT FROM`, `eqNullSafe`, `COALESCE` e `NOT EXISTS`.
- **Quarentena e Exclusão Física LGPD:** tabelas de quarentena/DLQ herdam ACLs, criptografia e retenção da origem. Para direito ao esquecimento em tabelas Delta com *Deletion Vectors*, execute os 4 passos obrigatórios: `DELETE` -> `REORG TABLE ... APPLY (PURGE)` -> janela de retenção -> `VACUUM`.
- **Proibido AES-GCM linha a linha em Parquet:** destrói compressão e *data skipping*; use **Identity Vault** segregado ou pseudonimização determinística via **HMAC**.

## Idempotência, Functional Core e Migração

- Prefira `MERGE INTO` ou `replaceWhere` por lote/partição. **Nunca** combine `replaceWhere` com `partitionOverwriteMode = dynamic` no mesmo fluxo.
- Isole transformações puras no **Functional Core** sob `src/` (testáveis em memória a `US$ 0,00`) e migre notebooks `.ipynb` longos (> `250` linhas) via **Strangler Fig**, validando equivalência com `SHALLOW CLONE` e `EXCEPT ALL`.

## Grounding Databricks, Release Notes e Guardrails

- Consulte o plugin oficial `databricks` para **Lakeflow Jobs**, **Spark Declarative Pipelines**, Serverless e **Lakebase**, e valide catálogos, schemas e linhagem via MCP (**Unity Catalog** e **SQL Warehouse**) sem inventar identificadores.
- Para detalhes de **DQX v0.18**, **Metric Views YAML 1.1**, **Unity Ontology**, **Lakeflow Connect**, URLs oficiais, canais de Release Notes e guardrails OWASP (`LLM01`, `ASI01`, `MCP03`, `LLM02` com `dbutils.secrets`), leia [Referência Databricks, Lakeflow e Release Notes](references/databricks-grounding-and-releases.md).
