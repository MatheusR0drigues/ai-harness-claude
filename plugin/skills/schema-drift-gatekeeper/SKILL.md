---
name: schema-drift-gatekeeper
description: "Detecção proativa de Schema Drift entre produtor e consumidor: validação estrita em fronteiras (Pydantic v2, Pandera, StructType), gate spark-antipatterns, pyspark.testing (ignoreNullable=False), Column Mapping em streaming e linhagem até Metric Views, Unity Ontology e PBIP/TMDL."
---

# Schema Drift Gatekeeper

Protocolo preventivo para impedir que alterações silenciosas de schema no produtor quebrem pipelines Silver/Gold, APIs, Metric Views, ontologias de IA ou modelos semânticos BI/TMDL em produção.

## Pontos de Controle Obrigatórios e Gate `spark-antipatterns`

1. **Fronteira de Ingestão e Bloqueio Estático (`spark-antipatterns`):**
   - Nunca confie em `inferSchema=True`, `input_file_name(` (substitua por `_metadata.file_path`) ou dicionários sem validação em ingestões críticas de produção.
   - Declare o esquema explicitamente com `StructType` (PySpark), **Pandera** (DataFrames analíticos) ou **Pydantic v2** (payloads JSON/APIs), distinguindo campos obrigatórios de opcionais.
   - O gate estático **`spark-antipatterns`** (`.py`, `.ipynb`, `.sql`) bloqueia `inferSchema=True`, `mergeSchema`, `overwriteSchema`, `input_file_name(`, `SELECT *` em Gold/views, `CONSTRAINT ... EXPECT (...)` sem `ON VIOLATION` (`DROP ROW` / `FAIL UPDATE`), conflito `replaceWhere` + `partitionOverwriteMode = dynamic` e `NOT IN (SELECT ...)`.

2. **Modos Explícitos de Evolução e Streaming:**
   - Rejeite ou roteie para quarentena colunas inesperadas com tipo incompatível, em vez de deixar `mergeSchema` ou `overwriteSchema` alterarem tipos silenciosamente (`int` -> `string` ou perda de precisão decimal).
   - Em ingestões streaming Delta (Auto Loader / Lakeflow), habilite **Column Mapping** e configure `schemaTrackingLocation` para evoluções aditivas controladas (planejando os dois reinícios operacionais exigidos pela evolução de schema no estado do stream).
   - Toda evolução aditiva permitida deve atualizar o contrato ODCS e os testes de contrato no mesmo conjunto de alterações.

3. **Linhagem Consumidora (SQL, Metric Views, Ontologia e PBIP):**
   - Ao renomear, remover ou mudar tipo de coluna na camada Gold ou em API de dados:
     - Rastreie dependências em queries SQL (evitando `SELECT *`), **Metric Views** YAML 1.1 e termos modelados da **Unity Ontology**.
     - Verifique arquivos `.tmdl`, expressões Power Query M e referências de visuais `.pbir` (`visual.json`) para detectar campos quebrados antes do merge.

## Regras para Código e Testes

- Proíba `SELECT *` em tabelas Gold, views públicas e queries de origem consumidas por BI.
- Adicione testes de compatibilidade retroativa com *fixtures* sintéticas usando `assertSchemaEqual(..., ignoreNullable=False)` (explícito no Spark 4.x, onde o default é `True`).
- Quando ocorrer *drift* inesperado em runtime, falhe rápido na camada de validação ou desvie o lote para tabela de quarentena com alerta contendo apenas nomes de coluna e tipos divergentes (sem vazar valores com PII nos logs).
