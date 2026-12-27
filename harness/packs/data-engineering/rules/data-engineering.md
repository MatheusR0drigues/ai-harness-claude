---
paths:
  - "**/*.py"
  - "**/*.ipynb"
  - "**/*.sql"
---

# Engenharia de Dados (PySpark, Delta Lake e Medallion)

Regras específicas do projeto para código PySpark, notebooks `.ipynb`, consultas SQL e pipelines analíticos (verificadas pelo gate `spark-antipatterns`).

## Performance e Memória no Driver

- Nunca chame `.toPandas()` nem `.collect()` sobre DataFrames Spark sem `.limit(...)` explícito antes da coleta no driver.
- Substitua UDFs Python linha-a-linha (`@udf`, `udf()`, `spark.udf.register()`) por funções nativas de `pyspark.sql.functions`, expressões Spark SQL ou `@pandas_udf` vetorizada com Apache Arrow.
- Prefira Liquid Clustering (`CLUSTER BY`) e Deletion Vectors ao criar tabelas Delta com carga ou `MERGE` frequente; mantenha `spark.sql.adaptive.enabled = true`.
- Evite `.cache()` e `.persist()` manuais redundantes quando o motor já oferece cache gerenciado de disco; ao usar `.persist()` em iteração, faça `.unpersist()`.

## Higiene de Notebooks (`.ipynb`) e Functional Core

- Nunca versione arquivos `.ipynb` com células de código contendo `outputs` salvos (limpe as saídas antes do commit).
- Mantenha notebooks `.ipynb` enxutos (`<= 250` linhas de código): extraia transformações de negócio puras para o **Functional Core** sob `src/` (sem I/O) e migre notebooks longos via *Strangler Fig*.

## Qualidade, Nulos, Escritas e LGPD em Pipelines

- Respeite a invariante de conservação de registros entre estágios com qualidade aplicada: `count(entrada) == count(limpos) + count(quarentena)`.
- Em pipelines declarativos SQL/Python, declare Expectations com ação explícita (`CONSTRAINT ... EXPECT (...) ON VIOLATION DROP ROW | FAIL UPDATE` ou `@dp.expect_or_drop` / `@dp.expect_or_fail`); evite `EXPECT` sem `ON VIOLATION`.
- Nunca combine `replaceWhere` com `partitionOverwriteMode = dynamic` no mesmo fluxo de escrita; em SQL, trate lógica ternária de `NULL` evitando `NOT IN (SELECT ...)` e `col != 'X'` sem guarda (prefira `IS DISTINCT FROM`, `eqNullSafe` e `NOT EXISTS`).
- Tabelas e filas de quarentena/DLQ herdam obrigatoriamente as mesmas ACLs, mascaramento, criptografia e política de retenção curta/LGPD da camada de origem. Para exclusão física LGPD com Deletion Vectors, execute `DELETE` -> `REORG TABLE ... APPLY (PURGE)` -> janela de retenção -> `VACUUM` (e evite `AES-GCM` linha a linha em Parquet).
- Em fronteiras externas de ingestão, declare esquema explícito (`StructType`, Pandera ou Pydantic v2) alinhado ao contrato ODCS em vez de depender de `inferSchema=True`, `input_file_name(`, `mergeSchema`, `overwriteSchema` ou `SELECT *`.

## Testes de Transformação

- Teste regras de transformação do **Functional Core** em memória com DataFrames sintéticos determinísticos, `StructType` explícito, `assertDataFrameEqual(..., checkRowOrder=False)` e `assertSchemaEqual(..., ignoreNullable=False)` (explícito no Spark 4.x).

## Skills Relacionadas

- Carregue `medallion-lakeflow` ao projetar camadas Bronze/Silver/Gold, Lakeflow/Spark Declarative Pipelines, Expectations, CDC/SCD Tipo 2, Lakebase ou Unity Catalog.
- Carregue `spark-delta-optimization` ao otimizar PySpark/Delta Lake (AQE, Liquid Clustering, Deletion Vectors, UniForm, Change Data Feed e `MERGE INTO`/`replaceWhere`).
- Carregue `dataops-ci-cd` ao configurar Databricks Asset Bundles (DABs), pipelines Write-Audit-Publish (WAP), Databricks CLI ou testes PySpark em CI.
