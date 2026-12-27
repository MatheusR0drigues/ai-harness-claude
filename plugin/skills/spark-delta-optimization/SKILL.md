---
name: spark-delta-optimization
description: "Otimização prática de PySpark e Delta Lake: diagnóstico via Spark UI, AQE, Liquid Clustering (CLUSTER BY), Deletion Vectors, UniForm, Change Data Feed, Spark 4.x/DBR 17.3+ (ANSI e pyspark.testing), Column Mapping, SHALLOW CLONE, LGPD e Functional Core. Use quando diagnosticar gargalos Spark ou definir layout físico Delta. Não use para modelagem Medallion (use medallion-lakeflow) ou CI/CD (use dataops-ci-cd)."
---

# Otimização de PySpark e Delta Lake

Diretrizes práticas para diagnosticar e corrigir gargalos de custo, memória e latência em jobs PySpark e tabelas Delta Lake antes de escalar cluster ou memória de driver.

## Diagnóstico Primeiro (Ordem de Análise)

1. Inspecione o **Spark UI / Query Profile** para localizar o gargalo dominante:
   - *Skew* (uma tarefa demora muito mais que a mediana do stage).
   - *Spill* em disco (`Spill (Memory)` / `Spill (Disk)`).
   - *Small Files* (milhares de arquivos pequenos lidos ou gravados).
   - *Shuffle* excessivo (troca de dados entre nós antes de filtros).
2. Verifique o plano físico (`df.explain("formatted")`) para confirmar *predicate pushdown* e poda de partições/arquivos.

## Vetorização, Memória do Driver e Spark 4.x (DBR 17.3+)

- **Proibido `.toPandas()` e `.collect()` sem `.limit(...)`:** nunca puxe volumes abertos para a memória do driver (risco de `OutOfMemoryError`). Amostragens usam `.limit(N)` explícito; agregações e exportações permanecem distribuídas.
- **Substitua UDF Python linha-a-linha (`@udf` / `udf()` / `spark.udf.register`)** por:
  1. Funções nativas `pyspark.sql.functions` ou expressões Spark SQL (executadas na JVM/Photon).
  2. `@pandas_udf` com **Apache Arrow** vetorizado quando lógica Python personalizada for inevitável.
- **Reduza `.cache()` e `.persist()` manuais** quando o motor contar com Photon e Disk Cache gerenciado; cache manual mal dimensionado pressiona a JVM e gera despejo em disco. Quando usar `.persist()` em fluxo iterativo, garanta `.unpersist()` ao final.
- **Modo ANSI padrão no DBR 17.3+:** `spark.sql.ansi.enabled = true` passa a ser o padrão no Spark 4.x / **DBR 17.3**+; casts inválidos, divisão por zero e overflow falham explicitamente em vez de retornar `NULL` silenciosamente (use `try_cast` apenas quando tolerância a dado sujo for intencional).
- **Functional Core em memória (`US$ 0,00`):** extraia transformações puras para `src/` e valide localmente com `pyspark.testing` (`assertDataFrameEqual`, `assertSchemaEqual`, `PySparkAssertionError`). Passe explicitamente `ignoreNullable=False` (pois no Spark 4.x o default mudou para `True`) e `includeDiffRows=True` para diagnosticar divergências determinísticas sem subir cluster remoto.

## Layout Físico Delta Lake, Retenção e Shuffle

- **Liquid Clustering (`CLUSTER BY`):** prefira `CLUSTER BY (col_filtro, col_join)` em tabelas novas no lugar de `PARTITIONED BY` rígido ou `ZORDER` legado, acompanhado de `OPTIMIZE` periódico.
- **Deletion Vectors & Predictive I/O:** mantenha Deletion Vectors habilitados em tabelas com `MERGE`/`UPDATE`/`DELETE` frequentes para evitar reescrita completa de arquivos Parquet (*Copy-on-Write*).
- **Adaptive Query Execution (AQE):** deixe `spark.sql.adaptive.enabled = true` para coalescência automática de partições pós-shuffle e mitigação dinâmica de *skew joins*.
- **Salting controlado:** quando houver chave altamente assimétrica não resolvida por AQE ou `broadcast()` de tabela pequena, aplique prefixo aleatório (*salt*) em duas fases de agregação ou join.
- **SHALLOW CLONE e `VACUUM`:** em Unity Catalog, `VACUUM` é *clone-aware* e preserva arquivos referenciados por clones ativos; em tabelas legadas não-UC, o `VACUUM` na origem pode remover arquivos ainda apontados pelo clone.
- **Column Mapping (`id` vs. `name`):** em Delta OSS o recurso é irreversível; no Databricks (`DBR 15.4 LTS`+), a desabilitação controlada exige `ALTER TABLE ... DROP FEATURE 'columnMapping'` após reescrita compatível dos arquivos.
- **Retenção para `RESTORE TABLE`:** alinhe `delta.logRetentionDuration` e `delta.deletedFileRetentionDuration` com a mesma janela operacional para que `RESTORE TABLE` não falhe por ausência de arquivos físicos já removidos pelo `VACUUM`.
- **Armadilhas de escrita e SQL 3VL:** nunca combine `replaceWhere` com `partitionOverwriteMode = dynamic` (sobrescrita dinâmica conflita com o predicado explícito); substitua `NOT IN (SELECT ...)` por `NOT EXISTS` devido à lógica ternária de `NULL`.
- **Exclusão física LGPD e criptografia:** em tabelas com Deletion Vectors, execute os 4 passos (`DELETE` -> `REORG TABLE ... APPLY (PURGE)` -> janela de retenção -> `VACUUM`). Evite criptografia **AES-GCM** linha a linha em colunas Parquet, pois destrói compressão colunar e *data skipping* (prefira Identity Vault ou HMAC).

## Checklist de Revisão Rápida

- [ ] Nenhuma chamada `.toPandas()` ou `.collect()` sem `.limit(N)` prévio (ou motivo documentado em teste).
- [ ] Zero `@udf` Python pura para transformações simples de string, data ou matemática.
- [ ] Filtros e projeções de colunas aplicados o mais cedo possível antes de `join` e `groupBy`, sem `NOT IN (SELECT ...)` nem `replaceWhere` + `partitionOverwriteMode = dynamic`.
- [ ] Transformações puras testadas no **Functional Core** com `pyspark.testing` (`ignoreNullable=False`) compatíveis com `spark.sql.ansi.enabled = true`.
- [ ] Tabelas Delta com `MERGE` frequente usam `Liquid Clustering` e Deletion Vectors, com `delta.logRetentionDuration` e `delta.deletedFileRetentionDuration` alinhadas antes de `VACUUM`.

## Protocolo Delta Avançado, Release Notes e Referências

- Habilite **Delta UniForm** para interoperabilidade sem cópia de arquivos e **Change Data Feed (CDF)** para consumidores incrementais, mantendo escritas idempotentes via `MERGE INTO` ou `replaceWhere`.
- Para detalhes de protocolo (`docs.delta.io`, `spark.apache.org`, `docs.databricks.com`, `learn.microsoft.com`), canais de Release Notes DBR/Platform e guardrails OWASP (`LLM01`, `ASI01`, `MCP03`, `LLM02`), consulte [Protocolo Delta, UniForm, CDF e Release Notes](references/delta-protocol-and-releases.md).
