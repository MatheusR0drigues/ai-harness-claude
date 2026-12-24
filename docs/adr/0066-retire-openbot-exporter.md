# ADR-0066: Aposentadoria do Exportador e Dialeto OpenBot

- Date: 2026-12-23
- Status: Accepted (substitui [ADR-0027](0027-openbot-hookless-ci-and-dag-workflows.md); complementa [ADR-0009](0009-lock-the-bootstrap-root.md), [ADR-0014](0014-tamper-detection-baseline.md), [ADR-0028](0028-openbot-phase2-external-mode-and-portability.md) e [ADR-0049](0049-release-version-bump-gate.md))

## Context

O transpilador unidirecional OpenBot e seu dialeto *hookless* foram introduzidos na [ADR-0027](0027-openbot-hookless-ci-and-dag-workflows.md) para distribuir o espelho `ai-harness-openbot` ao ambiente `MatheusR0drigues/openbot-devinato`.

Na Onda 1 da migração, o único consumidor ativo (`MatheusR0drigues/openbot-devinato`, PR `#12`, `ADR-0010`) concluiu seu desacoplamento completo: passou a consumir diretamente os repositórios canônicos `ai-harness` + `ai-harness-claude` e internalizou o motor DAG e o overlay operacional próprios.

Sem consumidor ativo, manter o terceiro espelho no repositório canônico gerava custo contínuo de manutenção, sincronismo de templates, execução duplicada de exportadores na suíte `pytest` e superfície adicional de workflows e segredos de deploy em CI.

## Decision

1. **Remoção integral da superfície exclusiva OpenBot:**
   - Remover os módulos de exportação e dialeto (tools/export_openbot.py, tools/_openbot_templates.py e tools/openbot_dialect.py), o workflow exclusivo (.github/workflows/sync-openbot.yml) e as suítes exclusivas (tests/harness/test_export_openbot.py e tests/harness/test_openbot_dialect_and_dag.py).
   - Remover o job `sync-openbot` e a referência a `OPENBOT_SYNC_SSH_KEY` em `.github/workflows/sync-mirrors.yml`, mantendo apenas `source-gate` e `sync-claude`.
   - Restringir `tools/install.py` (`DIALECTS = ("antigravity", "claude")`, removendo `--dialect openbot`) e `plugin/scripts/spec_sync.py` (`SUPPORTED_TRANSPORTS = ("antigravity", "claude")`, removendo `_dispatch_openbot` e o transporte `"openbot"`).
   - Remover a leitura de export_openbot.py em `harness/packs/release-craft/scripts/check_changelog.py`, higienizar menções ao OpenBot em `plugin/skills/cross-repo-handoff/SKILL.md`, `plugin/skills/git-worktree-flow/SKILL.md`, `INSTALL_WITH_AGENT.md` e `README.md`, e sincronizar `tools/export_claude.py`.

2. **Preservação integral dos recursos canônicos e do histórico:**
   - Preservar integralmente os recursos canônicos da [ADR-0028](0028-openbot-phase2-external-mode-and-portability.md): `plugin/skills/verify-app/SKILL.md` (com cobertura migrada para `tests/harness/test_rule_content.py`), `plugin/skills/pr-via-rest-api/SKILL.md` + `plugin/scripts/pr_via_rest_api.py` como fallback genérico, modo externo (`--repo-root` / `--config`) em `scripts/harness/config.py`, `scripts/harness/verify.py` e `scripts/harness/doctor.py`, auditoria `check_secrets.py --diff` e o pack `harness/packs/bi-pbip/`.
   - Preservar as ADRs históricas (incluindo `0028`, `0054`, `0056` e `0059`), a pasta `specs/openbot-sync-exporter/` (mantida em `FORBIDDEN_DIRS` de `tools/export_claude.py`) e `"dag_runner.py"` em `EXTRA_LEGACY_RUNTIME_SCRIPTS` de `scripts/harness/init.py` para limpeza segura de consumidores legados.

3. **Governança, bump SemVer `0.21.0` e baseline de integridade (`ADR-0014`):**
   - Marcar [ADR-0027](0027-openbot-hookless-ci-and-dag-workflows.md) com `- Status: Superseded by ADR-0066`.
   - Aplicar bump SemVer `0.20.0 -> 0.21.0` sincronizado em `CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` e `tests/harness/test_version_sync.py`.
   - Manter `scripts/harness/cli.py` e `.agents/hooks.json` intocados ([ADR-0009](0009-lock-the-bootstrap-root.md)) e executar o refresh sancionado de `harness/baseline.json` via `scripts/harness/check_tamper.py --update` ([ADR-0014](0014-tamper-detection-baseline.md)) para refletir exclusivamente o novo digest de `scripts/harness/doctor.py`.

4. **Ações administrativas pós-merge (manuais pelo mantenedor humano):**
   - Arquivar o repositório remoto `MatheusR0drigues/ai-harness-openbot` no GitHub.
   - Revogar e remover o secret `OPENBOT_SYNC_SSH_KEY` e a variável `OPENBOT_SYNC_REPO` nas configurações do GitHub do `ai-harness` (bem como a Deploy Key correspondente no repositório arquivado).

## Consequences

- O grafo de distribuição passa a ter exatamente **2 dialetos** (`antigravity` e `claude`) e **1 único espelho CI** (`sync-claude.yml`), reduzindo manutenção, acoplamento morto e tempo da suíte de testes.
- Chamadas antigas com `--dialect openbot` em `tools/install.py` ou `--transport openbot` em `plugin/scripts/spec_sync.py` falham de forma explícita com código de saída diferente de `0`, sinalizado pelo bump minor `0.21.0` em `0.x`.
- Consumidores legados mantêm compatibilidade de migração e limpeza automática (`dag_runner.py` em `scripts/harness/init.py`), e todas as entregas genéricas originadas na `ADR-0028` permanecem disponíveis no kit canônico.
