---
paths:
  - "databricks.yml"
  - "resources/**/*.yml"
  - "resources/**/*.yaml"
  - "**/*.py"
  - "**/*.sql"
---

# Databricks Lakehouse, FinOps e Governança de Dados

Regras obrigatórias para bundles DABs (`databricks.yml`, `resources/**/*.y*ml`), código PySpark e SQL em workspaces Databricks.

## 1. Unity Catalog e Nomenclatura de Três Níveis

- Referencie todo objeto governado pelo **Unity Catalog** com nome totalmente qualificado em três níveis: `<catalog>.<schema>.<table>` (ou `<catalog>.<schema>.<view>` / `<catalog>.<schema>.<function>`).
- Nunca dependa do catálogo legado `hive_metastore` em pipelines novos ou em produção; isole ambientes por catálogo (`dev`, `staging`, `prod`) mantendo esquemas e nomes consistentes.

## 2. Caminhos Governados (Proibição de `dbfs:/` e Mounts Legados)

- É proibido usar caminhos `dbfs:/` (incluindo `dbfs:/mnt/...`) e mounts DBFS legados em código, configurações de jobs, pipelines ou bundles DABs.
- Use `/Volumes/<catalog>/<schema>/<volume>/...` para dados não estruturados, checkpoints, landing zones e artefatos gerenciados pelo Unity Catalog, e `/Workspace/...` para scripts Python, notebooks e arquivos de código versionados pelo bundle.

## 3. Declarative Automation Bundles (DABs) e Higiene de `SHALLOW CLONE`

- Em `databricks.yml`, configure `workspace.sync_mode: immutable` (ou modo equivalente que impeça deriva manual em produção) e `fail_on_active_runs: true` em deployments críticos para evitar sobreposição destrutiva de execuções.
- Em `mode: production`, execute sempre com `run_as` apontando para um Service Principal dedicado (nunca conta nominal de usuário) e evite `initial_manage_principal: users` em recursos criados pelo bundle.
- Para pacotes Python (`.whl`) empacotados pelo bundle, habilite `dynamic_version: true` garantindo rastreabilidade entre commits e artefatos.
- Em fluxos Write-Audit-Publish (WAP) ou PR Data Diff com `SHALLOW CLONE`:
  - Execute `DROP TABLE IF EXISTS <staging_catalog>.<staging_schema>.<clone_table>` para todos os clones efêmeros ao fechar ou mesclar o PR.
  - Configure TTL máximo de `7` dias no schema de staging (ex.: limpeza agendada para clones com mais de `7` dias) para evitar retenção órfã de arquivos Parquet após `VACUUM` na tabela de origem.

## 4. Serverless Compute, Micro-Batch e Limites FinOps

- Todo ambiente Serverless declarado em `environments` deve fixar `spec.environment_version` (ex.: `"2"`) e **nunca** incluir `pyspark` em `dependencies` (o runtime Serverless já provê Spark gerenciado).
- Toda tarefa Python (`spark_python_task` ou `python_wheel_task`) deve declarar explicitamente `environment_key` (Serverless) ou cluster (`job_cluster_key`, `new_cluster` ou `existing_cluster_id`).
- Para evitar custo contínuo `24x7`, evite `continuous: true` em jobs ou pipelines quando o SLA permitir micro-batch; prefira `.trigger(availableNow=True)` em PySpark ou `Trigger.AvailableNow()` e agendamento controlado.
- Em clusters clássicos (`new_cluster` ou `job_clusters`), defina `autotermination_minutes` entre `1` e `60` minutos (conforme `--max-autotermination-minutes` do gate `dabs-sanity`) ou vincule um `policy_id` governado; nunca deixe `autotermination_minutes: 0`.
- Respeite os limites do sandbox Serverless: teto de `1 GiB` de armazenamento local/efêmero no driver, ausência de acesso direto a RDD/`SparkContext`, sem suporte a R, sem init scripts customizados, sem depender de `cwd` relativo mutável e sem Spark UI clássica (use o perfil de consultas e System Tables).

## 5. Secret Scopes e Credenciais

- Nunca grave tokens (`dapi...`), chaves privadas, cabeçalhos `Authorization` ou senhas literais em `databricks.yml`, `resources/**/*.y*ml`, notebooks ou scripts.
- Parametrize referências via variáveis DABs (`${var.*}`) ou **secret scope** do Databricks (e `dbutils.secrets.get(scope=..., key=...)` em runtime) ou Unity Catalog Secrets; nunca imprima ou registre valores recuperados de segredos em logs ou células.

## 6. Terraform: `databricks_grant` vs. `databricks_grants`

- Distinga rigorosamente os dois recursos do provider Databricks em IaC:
  - `databricks_grant` (singular): é **aditivo** por principal e objeto; seguro quando múltiplas equipes ou módulos aplicam permissões independentes no mesmo catálogo/tabela.
  - `databricks_grants` (plural): é **autoritativo** sobre todo o objeto e sobrescreve/revoga quaisquer grants não declarados naquele bloco; use apenas quando o módulo Terraform detiver posse exclusiva integral das ACLs do recurso.

## 7. Lakeflow Connect (Ingestão Gerenciada)

- Prefira **Lakeflow Connect** para ingestão CDC gerenciada de fontes suportadas antes de construir conectores customizados, observando seus requisitos e limites operacionais:
  - Para MySQL de origem, exija `binlog_format=ROW` e `binlog_row_image=FULL` habilitados no servidor primário.
  - Verifique compatibilidade da topologia: há restrições conhecidas para MariaDB, conexões via RDS Proxy e leitura a partir de read replicas Aurora (conecte na instância primária ou conforme suporte oficial do conector).
  - Respeite o teto recomendado de `250` tabelas por pipeline de ingestão; particione em múltiplos pipelines quando ultrapassar esse limite.
  - Monitore colunas LOB (`BLOB`/`CLOB`/`TEXT`/`BINARY` extensos): valores acima de `10 MiB` sofrem truncamento silencioso no conector gerenciado.

## 8. Observabilidade e FinOps via System Tables

- Padronize consultas de custo e auditoria sobre **System Tables** do Unity Catalog:
  - **Custos (DBU):** consulte `system.billing.usage` com junção em `system.billing.list_prices`, reconciliando explicitamente registros de ajuste `RETRACTION` e `RESTATEMENT` para evitar distorções de faturamento.
  - **Execuções Lakeflow:** consulte `system.lakeflow.job_run_timeline` e `system.lakeflow.pipeline_update_timeline` aplicando deduplicação SCD2 (último registro válido por chave) antes de filtrar `delete_time IS NULL`.
  - **Auditoria e linhagem:** utilize `system.access` (`system.access.audit`, `system.access.table_lineage`, `system.access.column_lineage`) para rastrear acessos, impacto de schema e conformidade.

## 9. LGPD em Delta Lake, Criptografia e Functional Core / Imperative Shell

- **Exclusão física LGPD com Deletion Vectors (4 passos obrigatórios):**
  1. Execute `DELETE FROM <catalog>.<schema>.<table> WHERE ...` (marca os registros nos Deletion Vectors).
  2. Execute `REORG TABLE <catalog>.<schema>.<table> APPLY (PURGE)` para reescrever os arquivos Parquet afetados e remover fisicamente as linhas marcadas.
  3. Aguarde ou configure a janela de retenção (`delta.deletedFileRetentionDuration` e `delta.logRetentionDuration` alinhadas).
  4. Execute `VACUUM <catalog>.<schema>.<table>` para remover os arquivos físicos antigos do armazenamento.
- **Proibição de AES-GCM linha a linha em Parquet:** nunca implemente criptografia `AES-GCM` célula a célula/linha a linha diretamente dentro de colunas Parquet; essa prática destrói a compressão colunar, invalida *data skipping*/estatísticas min-max e infla drasticamente o armazenamento e o I/O. Use **Identity Vault** segregado (tokenização reversível controlada fora da tabela analítica) ou pseudonimização determinística via **HMAC** (com chave em secret scope/cofre) para joins analíticos sem expor PII.
- **Functional Core / Imperative Shell (`US$ 0,00` local):** mantenha transformações de negócio como funções puras em Python sob `src/` (sem chamadas a `spark.table`, `dbutils`, rede ou relógio real), isolando I/O e orquestração no *Imperative Shell*. Valide o *Functional Core* localmente em memória antes de acionar clusters remotos usando `pyspark.testing` (`assertDataFrameEqual` e `assertSchemaEqual(..., ignoreNullable=False)` explícito, pois o padrão do Spark 4.x é `True`).
