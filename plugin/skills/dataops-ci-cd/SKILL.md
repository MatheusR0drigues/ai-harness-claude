---
name: dataops-ci-cd
description: "CI/CD para DataOps e Lakehouse: Databricks Asset Bundles (DABs strict, Serverless, FinOps), promoção WAP e PR Data Diff com SHALLOW CLONE, Strangler Fig + Functional Core, pyspark.testing 4.x, Terraform grants e System Tables. Use ao configurar pipelines de entrega DataOps, DABs e gates de dados em CI. Não use para workflows genéricos sem dados/BI (use pipeline-ci-cd) ou modelagem Medallion (use medallion-lakeflow)."
---

# CI/CD para DataOps, Lakehouse e BI Versionado

Especialização de entrega contínua para plataformas de dados sobre a base universal de GitHub Actions e supply chain descrita em [pipeline-ci-cd](../pipeline-ci-cd/SKILL.md).

## Empacotamento Declarativo (DABs) e Promoção Multi-Ambiente

- **Databricks Asset Bundles:** empacote pipelines, jobs e permissões em `databricks.yml` e promova definições idênticas entre `dev`, `staging` e `prod`, parametrizando apenas catálogo, compute e identidades federadas OIDC por ambiente.
- Configure `workspace.sync_mode: immutable`, `fail_on_active_runs: true` em deployments críticos e `dynamic_version: true` para pacotes Python (`.whl`), garantindo rastreabilidade e evitando deriva manual.
- Valide o manifesto no Pull Request com `databricks bundle validate --strict` (em conjunto com o gate local `dabs-sanity`) antes de qualquer deploy, mantendo `cancel-in-progress: false` na chave `concurrency` de jobs de deploy/migração.
- **Compute Serverless e FinOps em Bundles:** fixe `environment_version` em `environments` (sem `pyspark` em `dependencies`); em clusters clássicos defina `autotermination_minutes` (`1..60`) ou `policy_id` governado; prefira `.trigger(availableNow=True)` / `Trigger.AvailableNow()` no lugar de `continuous: true` (`24x7`) sempre que o SLA permitir.
- **Terraform ACLs:** distinga `databricks_grant` (aditivo por principal, seguro entre módulos) de `databricks_grants` (autoritativo sobre todo o objeto — revoga permissões omitidas).

## Padrão Write-Audit-Publish (WAP), SHALLOW CLONE e Rollback

1. **Write & PR Data Diff:** crie um `SHALLOW CLONE` efêmero no schema de staging antes de atualizar a tabela publicada. Execute obrigatoriamente `DROP TABLE IF EXISTS` para todos os clones no fechamento/merge do PR e mantenha **TTL** máximo de `7` dias no schema de staging para evitar retenção órfã de arquivos após `VACUUM`.
2. **Audit:** valide contratos, regras de qualidade e a invariante de conservação `count(entrada) == count(limpos) + count(quarentena)`.
3. **Publish:** promova o ponteiro final para os consumidores apenas após aprovação integral da auditoria.
4. **Rollback transacional:** mantenha procedimento testado de reversão imediata em Delta Lake via `RESTORE TABLE <tabela> TO VERSION AS OF <n>` sem reconstruir o histórico completo.

## Gates Shift-Left e Strangler Fig (`US$ 0,00` Local)

- **Strangler Fig + Functional Core:** ao refatorar notebooks `.ipynb` (> `250` linhas), extraia regras de negócio para funções puras no **Functional Core** sob `src/` (sem I/O) e comprove equivalência em `SHALLOW CLONE` comparando a saída legada contra a nova via `EXCEPT ALL`.
- **PySpark em memória (Spark 4.x):** execute testes unitários locais usando `StructType` explícito, `assertDataFrameEqual(..., checkRowOrder=False)` e `assertSchemaEqual(..., ignoreNullable=False)` (explícito, pois no Spark 4.x o default é `True`) sem depender de cluster remoto.
- **Contratos ODCS e Schema Drift:** execute `data-contracts-sanity`, `datacontract lint` e `datacontract breaking` no padrão **ODCS** (*Open Data Contract Standard*) para bloquear quebras incompatíveis antes do merge.
- **Power BI PBIP/TMDL:** execute checagem estrutural de arquivos `.pbip`/`.pbir`/`.tmdl` (indentação por tabulação e ausência de PII em filtros JSON).

## Controles FinOps e Observabilidade via System Tables

- Configure limites de orçamento/alerta, *auto-termination* curto, políticas de retenção/limpeza (`VACUUM`) e o gate offline `dabs-sanity` para bloquear compute ocioso antes do merge.
- Padronize dashboards e alertas de custo/execução sobre **System Tables**:
  - **Custos (DBU):** `system.billing.usage` + `system.billing.list_prices`, reconciliando explicitamente registros `RETRACTION` e `RESTATEMENT`.
  - **Execuções Lakeflow:** `system.lakeflow.job_run_timeline` e `system.lakeflow.pipeline_update_timeline` com deduplicação SCD2 antes de filtrar `delete_time IS NULL`.
  - **Auditoria e linhagem:** `system.access` (`audit`, `table_lineage`, `column_lineage`).

## Releases Databricks CLI, Guardrails OWASP e Referências

- Acompanhe mudanças no esquema de `databricks.yml` e flags da CLI nos canais oficiais de Release Notes e proteja pipelines contra injeção de metadados (`LLM01`/`ASI01`/`MCP03`) e exposição de segredos (`LLM02`, incluindo `dbutils.secrets`).
- Leia [Databricks CLI, Releases e Guardrails OWASP](references/databricks-cli-and-security.md) para referências oficiais e checklist de segurança.
