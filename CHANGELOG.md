# Changelog

Todas as mudanças notáveis neste projeto são documentadas neste arquivo.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o versionamento segue [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [0.26.0] - 2026-12-29

### Adicionado

- **Repositório único multi-provedor — Claude Code + Claude Code ([ADR-0075](docs/adr/0075-unified-multi-provider-repo.md)):** promove Claude Code e Claude Code a provedores de primeira classe no mesmo repositório `ai-harness`, compartilhando um único `.harness/` no consumidor (`runtime/`, `core.toml`, `config.toml`, `baseline.json`, `catalog.toml`, `mcp-catalog.toml`, `packs/`) e um único `CLAUDE.md` neutro (importado por `CLAUDE.md` via `@CLAUDE.md`).
- **Registro extensível `DialectAdapter` em `scripts/harness/dialect.py` e `[project].providers` em `scripts/harness/config.py`:** centraliza contratos de hooks, regras, subagentes e tiers semânticos (`fast`/`balanced`/`frontier` -> `haiku`/`sonnet`/`inherit` em `claude` e `haiku`/`sonnet`/`inherit` em `claude`), `guidance_set` anti-traversal/symlink/junction para `CLAUDE.md` e suporte a `--agent claude|claude|all|auto` em `scripts/harness/init.py` (com `--sync-config` e padrão retrocompatível `["claude"]`), sem editar `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)).
- **Pacote Python `stdlib-only` (`src/ai_harness/`) e CLI `ai-harness` para `uvx` / PyPI:** adiciona backend PEP 517/660 in-tree (`requires = []`, `build-backend = "ai_harness._build_backend"`, `backend-path = ["src"]`) com bundle `_kit/`, `build_wheel`, `build_sdist`, `build_editable` e ponto de entrada `ai-harness` (`init`, `verify`, `doctor`, `catalog`, `recommend`) sem novas dependências externas.

### Alterado

- **Runtime dual-provider *fail-closed* (`payload.py`, `hook.py`, `guards.py`, `research_guard.py`):** normaliza payloads `claude` e `claude` no mesmo `Event`, envolve `PreToolUse` em `try/except BaseException` devolvendo negação explícita do provedor alvo (`claude`: código `0` + JSON `deny`; `claude`: código `2` + `stderr`), inclui `"Write"` em `FULL_WRITE_TOOLS`, protege `~/.claude/`, `$CLAUDE_CONFIG_DIR`, `.mcp.json`, `.claude/settings*.json`, `.claude/rules/{core,packs}/` e `.claude/{.mcp.json,mcp.json,mcp_config.json}`, e adiciona suporte nativo a `--agent claude` em `harness/packs/research-guard/scripts/research_guard.py`.
- **Sensores multi-provedor (`check_tamper.py`, `check_structure.py`, `doctor.py`) e `tools/install.py`:** audita todos os provedores ativos (`.claude/` e/ou `.claude/`, `CLAUDE.md` e/ou `CLAUDE.md`), calcula hashes canônicos de ambos os arquivos de hooks em `check_tamper.py`, permite menção textual documentada a `.claude` mantendo `PLUGIN_FORBIDDEN_DIRS` e `PRIVATE_TOKEN_HASHES` em `check_structure.py`, e faz `tools/install.py --agent` (alias `--dialect`) delegar diretamente a `scripts/harness/init.py`.
- **Documentação, skills e bump sincronizado para `0.26.0`:** atualiza `README.md` (incluindo nota sobre sincronia das `4` regras `project-owned` em `--agent all`), `INSTALL_WITH_AGENT.md`, skills acopladas e o bump SemVer MINOR em `pyproject.toml`, `uv.lock`, `src/ai_harness/__init__.py`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `tools/_claude_templates.py` (`ROOT_PLUGIN_JSON` e `PLUGIN_MANIFEST_JSON`), `tests/harness/test_version_sync.py`, `tests/harness/test_packaging_cli.py`, `tests/harness/test_doctor.py` e `CHANGELOG.md`, e refresh autorizado de `harness/baseline.json` para os `10` módulos protegidos documentados na `ADR-0075` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

### Descontinuado

- **Onda 1 de depreciação do espelho `ai-harness-claude` ([ADR-0075](docs/adr/0075-unified-multi-provider-repo.md)):** `tools/export_claude.py`, `tools/claude_dialect.py`, `tools/_claude_templates.py` e `.github/workflows/sync-mirrors.yml` permanecem operacionais nesta release (`0` edições em `.github/workflows/*`), mas estão formalmente depreciados em favor de `ai-harness` com `--agent claude` ou `--agent all`. A remoção e o arquivamento do espelho ocorrerão na Onda 2, após migração dos consumidores e autorização explícita do mantenedor humano.

## [0.25.0] - 2026-12-28

### Adicionado

- **Coletor determinístico `health_metrics.py` (`stdlib-only`, [ADR-0074](docs/adr/0074-health-metrics-code-gardening.md)):** adiciona `scripts/harness/health_metrics.py` (projetado automaticamente como `.harness/runtime/health_metrics.py` em repositórios consumidores), `100%` offline (`US$ 0,00`), somente leitura e com contrato JSON `v1.0` estritamente `LLM01`-safe (`0` texto livre em `stdout`, sem `reason`/`adr`, sem mensagens de commit, sem trechos de código-fonte e sem `stderr` bruto do `git`). Suporta `--zero-audit-skip`, `--check-baseline`, `--fail-on-expired-waiver` e `--sensor-report` com schema fechado.
- **Seção opt-in `[gardening]` e `[gardening.baseline]` em `scripts/harness/config.py`:** adiciona validação estrita e retrocompatível (`GardeningBaseline`, `GardeningSettings` e `_parse_gardening`) para `prod_include`/`prod_exclude`, janelas de análise, limites de orçamento da Zona 2 (`max_files_per_commit`, `max_lines_per_commit`) e linha de base `shrink-only` (`max_waivers`, `max_suppressions`, `max_boundary_exceptions`), sem permitir comandos executáveis em TOML e reaproveitando `[[audit.exceptions]]` da [ADR-0072](docs/adr/0072-audit-deps-waivers.md).

### Alterado

- **Skill `code-gardening` e template de configuração:** atualiza `plugin/skills/code-gardening/SKILL.md` e `plugin/skills/code-gardening/references/ci-finops-and-ratchet.md` com o uso do coletor `health_metrics.py` e adiciona o bloco comentado `[gardening]` em `harness/templates/harness.toml`.
- **Bump sincronizado para `0.25.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` (`ROOT_PLUGIN_JSON` e `PLUGIN_MANIFEST_JSON`), `tests/harness/test_version_sync.py`, `tests/harness/test_doctor.py`, `tests/harness/test_export_claude.py` e `CHANGELOG.md`, com refresh sancionado pelo proprietário de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.24.1] - 2026-12-28

### Alterado

- **Padrão do subagente `implementer` em `sonnet`:** atualiza `plugin/agents/implementer.md` (mantendo o frontmatter YAML sem `model:` fixo para escalada dinâmica até `model: inherit` após a 1ª falha de `verify --fast`), `plugin/rules/CLAUDE.md`, `plugin/rules/behavior.md`, `plugin/skills/spec-driven/SKILL.md`, `plugin/skills/spec-fast-track/SKILL.md`, `CLAUDE.md`, `harness/templates/CLAUDE.md`, `docs/harness-principles.md` e a descrição em `plugin/plugin.json` para delegar tarefas fechadas ao `implementer` em `"sonnet"`, preservando `researcher` em `haiku`/`haiku` e mantendo intacta a guarda `subagent_routing` em `scripts/harness/guards.py` ([ADR-0053](docs/adr/0053-gemini-helium-in-invoke-subagent.md)).
- **Exportador Claude Code (`tools/export_claude.py`):** adiciona traduções compostas para `modelo leve (High/Medium/Low)` -> `sonnet`/`model: sonnet` antes do fallback `modelo leve -> modelo leve`, adapta os patches `_must_replace` de `tests/harness/test_rule_content.py` e estende a cobertura anti-vazamento em `tests/harness/test_export_claude.py` (`0` vazamentos de roteamento Claude Code e preservação de `Neon` em `postgres-ci-integration` e `gemini-3.8-flash-tts` em `product-video-tutorial`).
- **Bump sincronizado para `0.24.1`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` (`ROOT_PLUGIN_JSON` e `PLUGIN_MANIFEST_JSON`), `tests/harness/test_version_sync.py`, `tests/harness/test_doctor.py`, `tests/harness/test_export_claude.py` e `CHANGELOG.md`, com refresh sancionado pelo proprietário de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.24.0] - 2026-12-27

### Adicionado

- **Waivers temporários e *fail-closed* para o gate `py-audit` (`[[audit.exceptions]]`, [ADR-0072](docs/adr/0072-audit-deps-waivers.md)):** adiciona a seção opcional `[audit]` com tabela de arrays `[[audit.exceptions]]` em `harness/templates/harness.toml` e `scripts/harness/config.py` (`AuditException`, `AuditSettings`, `_parse_audit` e `HarnessConfig.audit` com validação estrita de `id`, `reason`, `expires_at` em formato `"YYYY-MM-DD"`, `package` PEP 503, `only_when_unfixed` e `adr` sob `docs/adr/`), evoluindo `harness/packs/python/scripts/audit_deps.py` (com isolamento `stdlib-only` e retrocompatibilidade total quando sem waivers) para avaliar JSON do `pip-audit` de modo *fail-closed*, impor teto máximo de `90` dias e expiração inclusiva antes de invocar subprocessos, emitir `AUDIT EXCEPTION` / `AUDIT EXCEPTION STALE` e bloquear automaticamente quando existir versão corrigida upstream (`only_when_unfixed = true`), além da documentação em `harness/packs/python/rules/python.md`.

### Alterado

- **Bump sincronizado para `0.24.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` (`ROOT_PLUGIN_JSON` e `PLUGIN_MANIFEST_JSON`), `tests/harness/test_version_sync.py`, `tests/harness/test_doctor.py`, `tests/harness/test_export_claude.py` e `CHANGELOG.md`, com refresh sancionado de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.23.0] - 2026-12-27

### Adicionado

- **Pack opcional `databricks` (`16` packs) e gates `stdlib-only` de dados ([ADR-0068](docs/adr/0068-databricks-data-ai-first.md)):** adiciona `harness/packs/databricks/` (`pack.toml`, regra `databricks.md` e gate `dabs-sanity` em `check_dabs_sanity.py` cobrindo DABs, Serverless Compute, segredos, FinOps e streaming), cria o gate `data-contracts-sanity` (`harness/packs/data-contracts/scripts/check_data_contracts.py` para ODCS v3.x e contratos híbridos/sidecars `.sha256`), estende `scripts/harness/verify.py::glob_variants` para `requires_glob` separado por vírgula e adiciona detecção determinística em `scripts/harness/catalog.py`.
- **Skill `standalone` `code-gardening`, integridade de testes e regras `AGENT-CI` ([ADR-0069](docs/adr/0069-code-gardening-and-test-integrity.md)):** adiciona `plugin/skills/code-gardening/` (`SKILL.md` + `references/ci-finops-and-ratchet.md` com 5 zonas *Safe Outputs*, *Reproduce-First*, *Ciclo Ratchet* e travas FinOps opt-in), o sensor `stdlib-only` `harness/packs/python/scripts/check_test_integrity.py` (registrado como `py-test-integrity` no pack `python`, `test-integrity` em `harness.toml` e seção `[test_integrity]` em `scripts/harness/config.py`) e as regras `AGENT-CI-001`..`AGENT-CI-004` em `harness/packs/github/scripts/check_github_workflows.py`.
- **Skill `standalone` `ai-first-pipelines` e sensor `check_ai_query_guard.py` ([ADR-0070](docs/adr/0070-ai-first-pipelines.md)):** adiciona `plugin/skills/ai-first-pipelines/` (`SKILL.md` + `3` referências modulares cobrindo *Agent-Operable Data Pipelines*, Databricks `ai_query` Batch Inference, FinOps pré-voo *fail-closed*, WAP e `OWASP LLM/ASI`) e o verificador estático `stdlib-only` `scripts/harness/check_ai_query_guard.py` (`missing-fail-on-error`, `missing-output-control`, `missing-incremental-guard`).
- **Controles de privacidade criptográfica e FinOps de contexto ([ADR-0071](docs/adr/0071-privacy-context-and-mcp-hardening.md)):** adiciona `unkeyed-pii-hash` e `deprecated-fpe-mode` (`FF3`/`FF3-1`, NIST SP 800-38G Rev. 1 2PD) em `scripts/harness/check_code_risks.py`, teto estrito `< 24000` bytes (`AGENTS_MAX_BYTES`) para `CLAUDE.md`/`CLAUDE.md` e validação de frontmatter `globs:`/`paths:` contra vazamento global silencioso em `scripts/harness/check_structure.py` e `tools/export_claude.py`.

### Alterado

- **Atualização 2026 de skills, regras core/packs e correção de drifts documentais:** atualiza `8` skills (`medallion-lakeflow`, `spark-delta-optimization`, `dataops-ci-cd`, `data-contracts-odcs`, `schema-drift-gatekeeper`, `mcp-governance`, `secure-rag-design`, `harness-setup`), `2` regras de packs (`data-engineering.md`, `data-contracts.md`), `spark-antipatterns` (suporte multi-formato `.py`/Databricks Source/`.ipynb`/`.sql`), `plugin/rules/ai-security.md` + `vault-graph-rag` (pseudonimização tipada `<PERSON_1>`, `Vec2Text`, *hash pinning* SHA-256 de `tools/list` e *URL Mode Elicitation* `SEP-1036`), `plugin/rules/behavior.md` (Regra da Polaridade e estabilidade de *Prompt Caching*), além de `scripts/harness/guards.py`, `scripts/harness/init.py` e `docs/harness-principles.md`.
- **Sincronização do catálogo (`16` packs, `52` skills / `18` `standalone`) e bump para `0.23.0`:** sincroniza manifestos, documentação, exportador Claude e suíte de testes em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `CONTRIBUTING.md`, `INSTALL_WITH_AGENT.md`, `docs/CATALOG.md`, `tools/export_claude.py`, `tools/_claude_templates.py` e `CHANGELOG.md`, com refresh sancionado de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.22.0] - 2026-12-24

### Adicionado

- **Nova skill `standalone` `explainer-video` ([ADR-0067](docs/adr/0067-explainer-video-skill.md)):** adiciona `plugin/skills/explainer-video/SKILL.md` (`<= 120` linhas, `0` arquivos `.py`) e suas referências `editorial-stage-and-primitives.md` e `audio-capture-and-qa.md` para vídeos explicativos editoriais `16:9` (palco `stage.html` `1920x972`, física M3E sem `linear`, tokens W3C DTCG `2025.10`, captura Playwright `2x`, pipeline Audio-First `--mode draft` a `US$ 0,00` com opt-in `--mode studio` Vertex AI ADC, doca `libass` `1920x108` e masterização `-14,0 LUFS`), registrada em `harness/catalog.toml` sem `detect_hints` amplos.

### Alterado

- **Roteamento cruzado e catálogo com `50` skills (`16` `standalone`):** adiciona roteamento cruzado bidirecional entre `explainer-video` e `product-video-tutorial` (`SKILL.md` e `composes_with` recíproco em `harness/catalog.toml`), sincronizando a contagem de `50` skills em `plugin/plugin.json`, `README.md`, `CONTRIBUTING.md`, `docs/CATALOG.md`, `tools/export_claude.py` e `tools/_claude_templates.py`.
- **Bump sincronizado para `0.22.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` e `CHANGELOG.md`, com refresh humano de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.21.0] - 2026-12-23

### Adicionado

- **Registro arquitetural da aposentadoria do OpenBot ([ADR-0066](docs/adr/0066-retire-openbot-exporter.md)):** documenta a conclusão do desacoplamento no consumidor `openbot-devinato` (PR `#12`), a remoção integral da superfície exclusiva OpenBot, a preservação dos recursos canônicos da `ADR-0028` e as ações manuais pós-merge (arquivamento de `MatheusR0drigues/ai-harness-openbot` e revogação de `OPENBOT_SYNC_SSH_KEY`/`OPENBOT_SYNC_REPO`).

### Alterado

- **Simplificação para 2 dialetos e 1 espelho CI:** marca `ADR-0027` (`docs/adr/0027-openbot-hookless-ci-and-dag-workflows.md`) como `Superseded by ADR-0066`; atualiza `.github/workflows/sync-mirrors.yml` (mantendo apenas `source-gate` e `sync-claude`), `tools/export_claude.py`, `harness/packs/release-craft/scripts/check_changelog.py`, `INSTALL_WITH_AGENT.md`, `README.md` e `tests/harness/test_rule_content.py` (migrando os testes contratuais de `plugin/skills/verify-app/SKILL.md`), preservando `plugin/skills/pr-via-rest-api/` e `"dag_runner.py"` em `EXTRA_LEGACY_RUNTIME_SCRIPTS` de `scripts/harness/init.py`.
- **Bump sincronizado para `0.21.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py` e `CHANGELOG.md`, com refresh sancionado de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)) e mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)).

### Removido

- **Remoção *breaking* do exportador, dialeto, workflow e transporte OpenBot:** exclui export_openbot.py, _openbot_templates.py, openbot_dialect.py, sync-openbot.yml, o job `sync-openbot`, as suítes exclusivas test_export_openbot.py e test_openbot_dialect_and_dag.py, a opção `--dialect openbot` em `tools/install.py` (`DIALECTS = ("claude", "claude")`), o transporte `--transport openbot` / `_dispatch_openbot` em `plugin/scripts/spec_sync.py` (`SUPPORTED_TRANSPORTS = ("claude", "claude")`) e menções OpenBot em `plugin/skills/cross-repo-handoff/SKILL.md` e `plugin/skills/git-worktree-flow/SKILL.md`.

## [0.20.1] - 2026-12-23

### Corrigido

- **Remoção automática de grupos de invocação aposentados em `cli.py init --force`:** `scripts/harness/dialect.py` adiciona `RETIRED_TEMPLATE_GROUPS` (`harness-pre-invocation` e `harness-post-invocation`, aposentados pela [ADR-0065](docs/adr/0065-harness-performance-hooks-and-concurrency-isolation.md)) em `_is_kit_group()`, fazendo com que `kit_items()` e `strip_kit()` removam automaticamente esses grupos legados em consumidores `.harness/` (`v0.18–v0.19`) e legados (`<= v0.17`) durante `cli.py init --force`, mantendo preservados grupos de terceiros em `PreInvocation`/`PostInvocation` e detectando reinjeção em `check_tamper.py`.
- **Proteção contra `KeyError` em `scripts/harness/check_structure.py`:** `_check_entry()` verifica `event in HOOK_EVENTS` antes de formatar a mensagem de comando exato, evitando `KeyError: 'PreInvocation'` quando um repositório ainda possui chamada legada ao `cli.py` sob evento não renderizado.

### Alterado

- **Bump sincronizado para `0.20.1`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py` e `CHANGELOG.md`, com atualização humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.20.0] - 2026-12-23

### Adicionado

- **Governança e isolamento de concorrência em `/swarm` ([ADR-0065](docs/adr/0065-harness-performance-hooks-and-concurrency-isolation.md)):** adiciona `docs/adr/0065-harness-performance-hooks-and-concurrency-isolation.md`, lockfile atômico por worktree `STATE_DIR/verify-<repo_sha16>.lock` (`O_CREAT | O_EXCL`, TTL `300 s`, detecção de PID vivo cross-platform e timeout `60 s` *fail-closed*) em `scripts/harness/hook.py:fast_verify`, além de `tests/harness/conftest.py` (com `exported_claude_repo` em escopo de sessão, `isolated_env`, `copy_tree_clean` e `rmtree_readonly` para teardown no Windows) e `tests/harness/test_pytest_hygiene.py`.

### Alterado

- **Paralelização determinística, `.venv` direta e inventário compartilhado (`verify.py` e sensores `stdlib`):** `scripts/harness/verify.py` passa a suportar `--jobs N` / `HARNESS_VERIFY_JOBS` (padrão `min(4, os.cpu_count() or 1)`), despacho direto de executáveis em `.venv` com fallback `_fallback_uv_command`, herança de `PYTHONDONTWRITEBYTECODE` e criação/limpeza em `finally:` do inventário compartilhado anti-spoofing `AI_HARNESS_FILE_INVENTORY` `v1` consumido por `check_secrets.py` (espelho byte-idêntico em `plugin/scripts/check_secrets.py`), `check_untrusted.py` e `check_code_risks.py`; `check_structure.py` memoiza `_sha256_token` e consolida caminhadas em `plugin/` e `harness/packs/`; `check_test_determinism.py` deriva raízes estáticas de `[determinism] include` e poda caches `.pytest_cache`/`.ruff_cache`/`.mypy_cache`; `guards.py` armazena em cache `_safe_secret_settings` por `(mtime_ns, size)`.
- **Latência de hooks, suíte `pytest` e isolamento na recuperação de integridade:** `scripts/harness/hook.py` passa a importar `guards` sob demanda (PEP 562 `__getattr__`) e resolve `resolve_stop_root` preguiçosamente com fast-path zero-git; `pyproject.toml` configura `tmp_path_retention_policy = "failed"` e o marcador `integration` para testes E2E aninhados, eliminando duplicações em `test_export_openbot.py` e `test_export_claude.py` e convertendo loops repetitivos de `test_issue_39`/`test_issue_41` para chamadas in-process; `scripts/harness/cli.py` isola `recover_integrity_snapshot` por `_repo_hash(root)` e limpa journals bem-formados expirados de outras sessões mantendo recusa *fail-closed* (aplicação humana per [ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)).
- **Bump sincronizado para `0.20.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py` e `CHANGELOG.md`, com atualização humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

### Removido

- **Grupos `no-op` `PreInvocation` e `PostInvocation` do kit Claude Code:** removidos `harness-pre-invocation` e `harness-post-invocation` de `harness/templates/settings.claude.json`, `.claude/settings.json`, `dialect.TEMPLATE_GROUPS` e `dialect.RENDERED_EVENTS` (`scripts/harness/dialect.py`), mantendo ambos válidos em `dialect.KNOWN_EVENTS` (e `handle_invocation` em `hook.py`) para hooks de terceiros e preservando `"matcher": ""` em `PreToolUse` e `PostToolUse`.

## [0.19.2] - 2026-12-23

### Corrigido

- **`spec-board-mcp` — resolução de workspace e diagnóstico de kit legado:** `packages/spec-board-mcp/src/server.ts` resolve a raiz do workspace na precedência `--workspace` → `SPEC_BOARD_WORKSPACE` → `CLAUDE_PROJECT_DIR` → `process.cwd()` (ignorando valores apenas com espaços), exibe `Workspace: <raiz>` no resumo textual, no cabeçalho do painel (`data-testid="workspace-root"`, via `textContent`) e em todos os erros (inclusive propagando `isError: true` no painel); `packages/spec-board-mcp/src/validate.ts` detecta kits legados sem suporte a `--json` (incluindo `SPEC USAGE ERROR: expected \`--all\` or one spec folder`) e retorna `VALIDATOR_UNSUPPORTED` com raiz, script encontrado e orientação para atualizar o kit, executando a detecção apenas após falha de parse de `spec-state.v1` com amostra truncada (anti-falso-positivo e anti-ReDoS).
- **`spec-board-mcp` — isolamento de ambiente e confinamento em escopo `user`:** `resolveValidatorScript` verifica `lstat`/`realpath` dentro da raiz do workspace, `resolvePythonBinary` utiliza apenas o Python do sistema (sem executar `.venv` do repositório aberto) e `execFile` recebe uma allowlist mínima de variáveis de ambiente (`PATH`, `SYSTEMROOT`/`COMSPEC`/`PATHEXT`, `HOME`/`USERPROFILE`, `TMP`/`TEMP`/`TMPDIR`, `AI_HARNESS_SYNC_DIR`, `PYTHONUTF8`, `PYTHONIOENCODING`).
- **Mensagem de bloqueio em `privileged_config` ([ADR-0064](docs/adr/0064-privileged-guard-access-message.md)):** `scripts/harness/guards.py` mantém o bloqueio de Python inline com `extra_args` em arquivos privilegiados (como `.mcp.json`) e ajusta a mensagem de `shell modification targeting privileged` para `shell access/modification targeting privileged`.

### Alterado

- **Catálogo MCP e documentação de consumidor:** `harness/mcp-catalog.toml`, `packages/spec-board-mcp/README.md` e `plugin/skills/mcp-governance/SKILL.md` passam a recomendar `spec-board-mcp` em escopo `user` com caminho absoluto de `server.mjs`, sem `--workspace` e com modelo explícito de *Workspace Trust*.
- **Bump sincronizado para `0.19.2`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py` e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e com atualização humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.19.1] - 2026-12-22

### Corrigido

- **Caminhos legados em `.md` instalados (`K-01`, [ADR-0063](docs/adr/0063-strict-dotdir-markdown-rewrite-and-structure-gate.md)):** `scripts/harness/init.py` aplica `_rewrite_consumer_markdown` em arquivos `.md` `kit-owned` (`kit_files`, `pack_files`, `extra_skill_files`), cobrindo `scripts/harness/` (preservando `scripts/harness/cli.py init`), `harness/packs/`, `harness/core.toml`, `harness/baseline.json`, `harness/catalog.toml`, `harness/mcp-catalog.toml`, `harness/pbip-sanity-baseline.json` e `harness.toml`, e preservando `<ai-harness>/...`, `../`, `origin/main:...` e citações legadas em `adocao.md`; no dialeto Claude, aplica o 4º mapeamento `.claude/rules/` -> `.claude/rules/project/` e `.claude/rules/core/`, e atualiza `plugin/rules/CLAUDE.md` para reconhecer `.harness/runtime/verify.py` e `scripts/harness/verify.py`.
- **Migração seletiva de `anti-patterns.md` no dialeto Claude (`K-02`, Opção A):** `tools/export_claude.py` reescreve `paths:` apenas na migração flat→project quando o frontmatter YAML inicial possui exatamente `1` entrada igual a `.claude/rules/anti-patterns.md` (preservando filtros customizados, listas múltiplas e arquivos sem `paths:`); quando `.claude/rules/project/anti-patterns.md` já existe pós-`v0.18.0`, preserva o arquivo `project-owned` byte a byte e emite apenas `WARNING:`.
- **Migração atômica e fallback de leitura de `pbip-sanity-baseline.json` (`K-03`):** `scripts/harness/init.py` migra `harness/pbip-sanity-baseline.json` para `.harness/pbip-sanity-baseline.json` byte a byte (independentemente de `--packs`, com checagem symlink/`_is_within` e guarda antes do `unlink`, preservando ambos com `WARNING:` se divergirem); `harness/packs/bi-pbip/scripts/check_pbip_sanity.py` lê o caminho legado em fallback somente leitura com aviso em `stderr` (*fail-closed* em JSON inválido) mantendo `--write-baseline` em `.harness/`.
- **Endurecimento de `scripts/harness/check_structure.py`:** remove `_dotdir_equivalent_exists` para reprovar consumidores `.harness/` cujos `.md` `kit-owned` citem caminhos legados; ignora `"..." in raw` em `_local_markdown_refs` (`cross-repo-handoff/SKILL.md:34`) e reconhece `.claude/mcp_config.json` em `relax_kit` (`mcp-governance/SKILL.md:12`), validados por varredura de todos os `15` packs e skills não-meta com dupla execução de `init`.

### Alterado

- **Bump sincronizado para `0.19.1`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py` e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e com atualização humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.19.0] - 2026-12-22

### Adicionado

- **Catálogo MCP declarativo, recomendação opt-in e auditoria passiva ([ADR-0062](docs/adr/0062-mcp-catalog-and-spec-board.md)):** adiciona `harness/mcp-catalog.toml` (`schema_version = 1`, 11 servidores curados *First-Party First* com fallback `context7`), `scripts/harness/mcp_catalog.py` (`stdlib-only`, compatível com `Layout` `.harness/` e `harness/`), validação de `recommended_mcps` em `config.py` e 10 packs, projeção de `.harness/mcp-catalog.toml` + allowlist de migração legada em `init.py`, saída `recommended_mcps` + `trifecta_audit` em `cli.py init --recommend --json` sem escrita de configurações MCP (`MCP09`), gate estático `check_mcp_catalog` em `check_structure.py` e auditoria passiva offline (`--include-user-mcp`, `MCP01`/`MCP02`/`MCP04`/`MCP09`/`MCP10`/schema) em `doctor.py`.
- **Contrato JSON `spec-state.v1` com suporte cross-repo e nós humanos em `validate_spec.py --json`:** estende `scripts/harness/validate_spec.py` e `plugin/scripts/validate_spec.py` (byte-idênticos, `stdlib-only`) emitindo estado estruturado das specs (`phase`, `gates[1..4]` de dupla trava, `requirements`, `decisions`, `threats`, `tasks` com `executor` e `[-]`/`[x]`/`[ ]`, `waitingHuman`, `riskTier` delegado ao `evaluate_risk_tier` canônico *fail-closed* `P1..P5`, `crossRepo` com `spec.meta.json`/`.spec-lock.json`/`handoff-*.md`, `progress` com `handoffOrigin`/`peerSpec` e `sync` offline), preservando 100% da saída textual e subcomandos sem `--json`.
- **Pacote companheiro isolado `packages/spec-board-mcp/` com UI `v0.4.0`:** servidor MCP `stdio` somente leitura (`open_spec_board` com entrypoints `aux_pane`/`global` e `get_spec_snapshot` `visibility: ["app"]`) servindo `ui://spec-board/app.html` single-file (`< 10 MiB`, CSP `default-src 'none'`, Zod `jitless: true`, DOM seguro via `createElement`/`createElementNS` sem `innerHTML`/`eval`, design system Carbon Neutro Dark/Light + Okabe-Ito WCAG 2.2 AA, 22 ícones Duotone Linear, DAG SVG interativo `swimlanes`/`compact` com diferenciação de nós humanos, 4 abas + atalhos `1`–`4`, dupla trava em `sendMessage`, auto-poll `2000ms` por `snapshotSignature` e estados `WAITING_HUMAN`/`riskTier`/`crossRepo`/`sync`), validado pelo gate `spec-board-mcp` em `harness.toml`.

### Alterado

- **Skills, subagentes e paridade nos exportadores:** atualiza `mcp-governance`, `harness-setup`, `spec-driven/SKILL.md` (uso estritamente opcional de `open_spec_board`), `spec-driven/resources/progress.md` (`Handoff Origem`, `Spec Par` e dupla trava em `## Gates`) e `plugin/agents/implementer.md` (marcação `[-]` ao iniciar tarefa), mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)), `49` skills / `5` subagentes globais, âncora canônica OpenBot em `doctor.py` e exclusão de `packages/` em `tools/export_claude.py` e `tools/export_openbot.py`.
- **Bump sincronizado para `0.19.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, com atualização humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.18.0] - 2026-12-22

### Adicionado

- **Layout consolidado `.harness/` para repositórios consumidores ([ADR-0061](docs/adr/0061-harness-dotdir-layout.md)):** adiciona o descritor `Layout` (`SOURCE_LAYOUT` / `DOTDIR_LAYOUT`, `detect_layout`, `resolve_config_path`) em `scripts/harness/config.py`, projetando toda a infraestrutura do kit no consumidor sob `<alvo>/.harness/` (`config.toml`, `core.toml`, `baseline.json`, `catalog.toml`, `runtime/` sem `init.py`/`catalog.py` e `packs/<pack>/` sem `rules/` duplicado) enquanto preserva intacta a árvore da fonte canônica (`scripts/harness/`, `harness/`, `harness.toml`, `plugin/`).
- **Migração segura de consumidores legados por allowlist:** `scripts/harness/init.py` detecta instalações legadas (`harness.toml`, `scripts/harness/`, `harness/`, `.claude/rules/*.md` planos e comandos antigos em hooks), migra `harness.toml` para `.harness/config.toml` byte a byte preservando comentários (sem sobrescrever `.harness/config.toml` existente mesmo com `--force`), remove apenas arquivos `kit-owned` da allowlist explícita após escritas atômicas e limpa diretórios vazios estritamente com `os.rmdir` (proibido `shutil.rmtree`).
- **Organização recursiva no Claude Code e proteção estendida de guardas:** `tools/claude_dialect.py` e `tools/export_claude.py` organizam regras do consumidor em `.claude/rules/{core,packs,project}/` (preservando frontmatter `paths:` em `packs/`) com hooks de runtime e packs ancorados em `${CLAUDE_PROJECT_DIR}/.harness/...`; `scripts/harness/guards.py` e `scripts/harness/check_tamper.py` protegem todos os caminhos `kit-owned` sob `.harness/` e `.claude/rules/{core,packs}/` mantendo editáveis `.harness/config.toml` e `.claude/rules/project/`.

### Alterado

- **Compatibilidade dos packs, sensores e 3 dialetos:** adiciona `--exclude .harness` nos gates `ruff` (`py-format` e `py-lint`) em `harness/packs/python/pack.toml`; atualiza os scripts de packs (`audit_deps.py`, `check_test_determinism.py`, `verificar_comentarios.py`, `research_guard.py`, `check_spark_antipatterns.py`, `check_pbip_sanity.py` com suporte a `.harness/pbip-sanity-baseline.json`, `check_contract_hashes.py`), `validate_spec.py` (canonical + `plugin/scripts/`), `check_structure.py`, `doctor.py`, `tools/openbot_dialect.py` / `tools/export_openbot.py` (`.github/workflows/harness-verify.yml` apontando para `.harness/runtime/`) e `tools/install.py`; omite `docs/adr/0000-template.md` no Perfil `1` (`essential`).
- **Bootstrap dinâmico e bump sincronizado para `0.18.0`:** atualiza `scripts/harness/cli.py` (aplicação humana per [ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) com `RUNTIME_REL` e `PROTECTED_MODULES` dinâmicos compatíveis com Python `3.6+`; sincroniza `0.18.0` em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, com regeneração humana de `harness/baseline.json` via `check_tamper.py --update` ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.17.0] - 2026-12-22

### Adicionado

- **Novas skills de constelação (`azure-terraform-waf` e `anthropic-claude-api`, [ADR-0060](docs/adr/0060-retire-global-specialist-agents.md)):** adiciona `plugin/skills/azure-terraform-waf/` (`SKILL.md` + `references/official-docs-and-releases.md` para Azure WAF/CAF, Managed Identities/OIDC, Key Vault, Private Endpoints, AVM-first `azurerm`/`azapi`, `terraform test` com `mock_provider` e Azure MCP) e `plugin/skills/anthropic-claude-api/` (`SKILL.md` + `references/official-docs-and-releases.md` para Messages API `/v1/messages`, Prompt Caching, Adaptive Thinking e Extended Thinking legado, Tool Use, Batches e retries `429`/`529`), elevando o catálogo para `49` skills (`24` `constellation`, `15` `standalone`).
- **Novas regras de pack com ponteiros curtos explícitos:** cria `harness/packs/azure-cloud/rules/azure-cloud.md`, `harness/packs/github/rules/github.md`, `harness/packs/ai-engineering/rules/ai-engineering.md` e `harness/packs/data-contracts/rules/data-contracts.md` (`< 24000` bytes) para acionar o carregamento das respectivas skills de domínio no ponto de uso.

### Alterado

- **Migração com zero perda técnica para skills e regras de packs:** consolida todo o conhecimento exclusivo de Databricks, Power BI PBIP/Modo Estático (`ASI03`/`MCP09`) e GitHub Actions FinOps 2026 em `medallion-lakeflow`, `spark-delta-optimization`, `dataops-ci-cd`, `powerbi-pbip-tmdl` e `pipeline-ci-cd` com subpastas `references/` e gatilhos positivos/negativos em `description`; atualiza as regras `bi-pbip.md` (globs expandidos para `**/page.json`, `**/visual.json` e `**/bookmarks.json`), `data-engineering.md` e `chatbot-agents.md` com ponteiros curtos para suas skills.
- **Subagentes globais restritos aos `5` core e `create-specialist` local:** define `GLOBAL_AGENT_NAMES = CORE_AGENT_NAMES` em `scripts/harness/config.py`, libera nomes `*-architect` em `.claude/agents/` sem colisão, reorienta `create-specialist` exclusivamente para `.claude/agents/<dominio>-architect.md` (com `4` critérios de triagem e exemplar anônimo em `resources/specialist-example.md`) e atualiza documentação, templates e exportadores Claude Code e OpenBot para `49` skills e `5` subagentes.
- **Guia de migração do catálogo (`[agents].allow_override`):** projetos que declaravam qualquer um dos `5` agentes aposentados em `[agents].allow_override` no `harness.toml` passam a receber `ConfigError` até removerem as entradas obsoletas; especialistas locais em `.claude/agents/` passam a operar sem precisar de `allow_override`.
- **Bump sincronizado para `0.17.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e `harness/baseline.json` (refresh humano via `check_tamper.py --update`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)) preservados.

### Removido

- **Aposentadoria dos `5` subagentes especialistas globais:** remove `azure-architect`, `claude-architect`, `databricks-architect`, `github-architect` e `powerbi-architect` de `plugin/agents/`, de `GLOBAL_AGENT_NAMES` e da chave `agents` dos manifestos `pack.toml` (`azure-cloud`, `ai-engineering`, `data-engineering`, `bi-pbip`, `github`).

## [0.16.0] - 2026-12-22

### Adicionado

- **Fluxo multi-repositório de auditoria e entrega ([ADR-0059](docs/adr/0059-ecosystem-audit-and-delivery-workflow.md)):** adiciona `plugin/scripts/ecosystem_ops.py` (`stdlib-only`, sem `shell=True`, com subcomandos `gh-issues`, `git-parity`, `batch-plan` e `cleanup-worktrees`), isolamento de credenciais em memória via `--gh-user` (sem `gh auth switch`), redação `[REDACTED]`, delimitadores `[UNTRUSTED-GITHUB-DATA]` + neutralização anti-EchoLeak, detecção de *hotspots* (*single-writer* com `max_executors_per_repo = 1`), ordenação topológica de `cross_repo_deps` e remoção segura em `--dry-run` padrão (`git worktree remove` + `git branch -d`), acompanhados das 2 skills `standalone` `ecosystem-audit-triage` e `ecosystem-delivery-orchestrator` (com 4 arquivos em `references/`) e suíte determinística em `tests/harness/test_ecosystem_ops.py`.

### Alterado

- **Catálogo (`47` skills / `15` `standalone`) e paridade nos exportadores:** registra `ecosystem-audit-triage` e `ecosystem-delivery-orchestrator` em `harness/catalog.toml` com `detect_hints = ["docs/context/ecosystem-contracts.md"]` e `external_requirements = ["gh (opcional)", "terraform (opcional)"]` (mantendo `CORE_SKILL_NAMES` em `6`, os `15` packs existentes e `scripts/harness/catalog.py` intactos), atualiza `plugin/rules/CLAUDE.md` (`+1` linha no Mapa do Plugin), `plugin/skills/harness-setup/SKILL.md`, `plugin/plugin.json`, `docs/CATALOG.md`, `README.md`, `tools/export_claude.py` e `tools/export_openbot.py` (incluindo rewrite de `ecosystem_ops.py` e tradução de orquestração multi-repo).
- **Bump sincronizado para `0.16.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e `harness/baseline.json` (refresh humano via `check_tamper.py --update`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)) preservados.

## [0.15.1] - 2026-12-22

### Adicionado

- **Bloco sanitizado `desktop_session` no transporte `claude` de `spec_sync.py`:** atualiza `plugin/scripts/spec_sync.py` e `_CLAUDE_SPEC_SYNC_TRANSPORT` em `tools/export_claude.py` para emitir `desktop_session` (`initiation: "user_asked"`, `title`, `name`, `context: "fresh"`, `target_repo`, `cwd`, `use_worktree: true`, `wake_when_done: true`, `prompt` e `background >= 80` caracteres sem segredos nem código-fonte) no `dispatch --transport claude`, preservando `"command": "claude --print ..."` como fallback CLI e acrescentando `desktop_resume: SendMessage(to=local_...)` no `resume-hint` quando o `session_id` iniciar com `local_`.
- **Tradução Claude Desktop em `spec-driven/SKILL.md` e `cross-repo-handoff/SKILL.md`:** adiciona `_adapt_claude_spec_driven_skill` e `_adapt_claude_cross_repo_skill` em `tools/export_claude.py` (falhando ruidosamente com `_must_replace` em caso de drift) para priorizar `ToolSearch` + `mcp__ccd_session__start_session` (`use_worktree: true` para edição, `false` para leitura; caminho via `worktreePath` de `get_session`) e `SendMessage` (`local_<uuid>`), com fallback automático para `claude --print` / `claude --resume` + `spec_sync.py watch`, guardrail `LLM01` (`conferido_por_esta_sessao: false` + `spec_sync.py parity` confirmando `verify_passed: true`, `review_verdict: PASS` e digest) e proibição de `mcp__ccd_session_mgmt__archive_session` antes de confirmação explícita pós-push/PR/merge.
- **Promoção *in-place* no meio da spec:** adiciona diretiva inline em `plugin/skills/spec-driven/SKILL.md` formalizando a adição de `spec.meta.json` e `validate_spec.py --emit-handoff` na mesma pasta `specs/<feature>/` quando surgir impacto *downstream* ou dependência *upstream* durante `Design`/`Implement`.
- **Cobertura determinística:** adiciona testes em `tests/harness/test_export_claude.py` validando `desktop_session`, resolução de `cwd`, comprimento mínimo de `background`, sanitização EchoLeak, rejeição de segredos, fallback CLI, retomada `SendMessage`, diretivas traduzidas, promoção *in-place*, paridade com `plugin/scripts/spec_sync.py` e ausência de vazamentos.

### Alterado

- **Bump sincronizado para `0.15.1`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py` (`KIT_VERSION`), `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md`, `CHANGELOG.md` e testes de paridade, mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e atualização de `harness/baseline.json` sob execução humana (`python scripts/harness/check_tamper.py --update`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.14.0] - 2026-12-21

### Adicionado

- **Specs cross-repo híbridas/federadas, JCS `jcs-sha256-v1` e Selagem em Dois Tempos ([ADR-0058](docs/adr/0058-cross-repo-spec-and-human-dag.md)):** evolui `[ecosystem]` em `scripts/harness/config.py` (`role = "hybrid"`, `control_repo`, `owned_edges`, `consumed_edges`, `communicates_with`, `conformance_profiles`) e `_verify_spec_lock_file` em `scripts/harness/doctor.py`; adiciona validação de `spec.meta.json` (`xrepo-spec-meta-v1`), `.spec-lock.json` (`xrepo-lock-v1`), 4 classes taxonômicas (`api_data`, `bidirectional`, `semantic_state`, `fanout_1_to_n`), canonicalizador JSON determinístico `stdlib-only` `jcs-sha256-v1`, `--seal-lock` (rejeitando âncoras mutáveis e conflito `stale base_contract_digest`) e proteção do índice gerado `docs/context/ecosystem-contracts.md` em `scripts/harness/validate_spec.py` (espelhado byte-idêntico em `plugin/scripts/validate_spec.py`).
- **Handoff Brief extrativo e classificador `--risk-tier` *fail-closed*:** adiciona `--emit-handoff` (`<= 1500` tokens estimados, bloqueio de caminhos absolutos locais, segredos e EchoLeak) e `--risk-tier` (`TIER_1_HOTL` somente para `role == "consumer"` com as 5 pré-condições `P1..P5` simultâneas, mantendo `## Segurança`, `verify`, revisão independente e Gate Humano de PR obrigatórios) em `validate_spec.py`.
- **Nós humanos explícitos `- _Executor: humano_` e pausa `WAITING_HUMAN`:** adiciona `Task.executor` e guarda de sincronia contra `[x]` com antecessor obrigatório pendente em `validate_spec.py`; adiciona `DagTask.executor`, pausa imediata sem invocar `execute_fn`/`verify_fn` (`attempt=0`) e código de saída dedicado `3` em `DAG_RUNNER_PY` / `SPEC_DAG_RUNNER_PY` (`tools/_openbot_templates.py`), com cobertura determinística em `tests/harness/test_cross_repo_spec_and_dag.py` e `tests/harness/test_openbot_dialect_and_dag.py`.

### Alterado

- **Runtime enxuto no `plugin/scripts/spec_sync.py` e paridade de governança:** adiciona `--spec-meta`, `--contract-digest`, `--touched-edge` e papel `hybrid` em `spec_sync.py` sem lógica JCS ou `--risk-tier` (esquema v1 retrocompatível), atualiza `plugin/skills/spec-driven/SKILL.md` (`< 24000` bytes), `resources/{tasks,progress}.md` (`<= 45` linhas), `plugin/skills/cross-repo-handoff/SKILL.md` e `plugin/agents/{planner,implementer,code-reviewer}.md`, e garante paridade nos exportadores `tools/export_claude.py` e `tools/export_openbot.py`.
- **Bump sincronizado para `0.14.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` intocado ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e atualização de `harness/baseline.json` planejada como nó humano (`- _Executor: humano_`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.13.0] - 2026-12-21

### Adicionado

- **Skill de constelação `frontend-visual-craft` ([ADR-0056](docs/adr/0056-frontend-visual-craft-skill-and-web-ui-hardening.md)):** adiciona `plugin/skills/frontend-visual-craft/SKILL.md` cobrindo 6 pilares verificáveis (abertura por formato sem hero `100vh` em workspaces, tipografia fluida `clamp()`/`calc(rem + vw)` com limite de famílias/tamanhos, corte de ornamentos não-interativos, paleta intencional em W3C DTCG `oklch`/WCAG 2.2 AA/Dark Mode tonal, motion explícito sem `transition: all` e copy objetiva, mídia própria com *aspect ratio* e crítica visual em `1280x800`/`390x844` integrada a `verify-app` e `playwright-edge-synthetic` sob guardas `LLM01`/`LLM02`), com cobertura de testes em `tests/harness/test_rule_content.py`, `tests/harness/test_profiles.py` e `tests/harness/test_config.py`.

### Alterado

- **Pack `web-ui`, ponte em `ui_ux_design.md` e paridade para `45` skills:** registra `frontend-visual-craft` em `harness/packs/web-ui/pack.toml` e `harness/catalog.toml` (`22` `constellation`, `composes_with` recíproco e `CORE_SKILL_NAMES` intacto em `6`), inclui ponte enxuta em `harness/packs/web-ui/rules/ui_ux_design.md` preservando `< 24000` bytes e todos os pisos existentes, e sincroniza `plugin/plugin.json`, `docs/CATALOG.md`, `README.md`, `plugin/skills/harness-setup/SKILL.md`, `tools/export_claude.py` e `tools/export_openbot.py`.
- **Bump sincronizado para `0.13.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, mantendo `scripts/harness/cli.py` (ADR-0009) e `harness/baseline.json` (refresh humano via `check_tamper.py --update`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)) preservados.

## [0.12.1] - 2026-12-20

### Alterado

- **Motion Graphics nas skills de vídeo (`product-video-tutorial` e `changelog-patch-notes`):** enriquece `SKILL.md`, `references/architecture-and-adapters.md`, `references/motion-audio-and-qa.md` e `plugin/skills/changelog-patch-notes/SKILL.md` com física M3E (*Spatial Springs* Standard/Expressive vs. *Effects Springs* `ζ = 1,0`, `transform-origin` e pico de SFX), motion graphics nativos em HTML/CSS/SVG com fallback `PNG` estático, nitidez anti-aliasing de ícones/SVG (`geometricPrecision`, traço `>= 2 px` e supersampling `2x`), *stagger* de `4–6` frames, Bento Grids, Simplified UI (`SUI`), revelação progressiva de gráficos, SVG animado, matriz de módulos programáticos opcionais em segmentos `CFR` isolados / `.otio`, ritmo visual, acabamento `16 bpc`, `J-cuts`/`L-cuts`, Kit Multi-Cut e `Teste Mudo` no Estágio 2 de QA, mantendo `44` skills e `external_requirements` inalterado, com novos testes determinísticos em `tests/harness/test_product_video_skill.py`.
- **Bump sincronizado para `0.12.1`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, com atualização humana da baseline de integridade (`harness/baseline.json`, [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).

## [0.12.0] - 2026-12-20

### Adicionado

- **Sincronização determinística entre sessões (`synced-spec-handoff`, [ADR-0054](docs/adr/0054-synced-spec-handoff-and-session-ledger.md)):** adiciona `plugin/scripts/spec_sync.py` (`stdlib-only`) com Sync Ledger JSON fora do Git (`init`, `update`, `status`), validação criptográfica em disco de sidecars `.sha256` normalizados em LF e continuidade de ondas (`parity`), watcher zero-token compatível com `fullyIdle: false` (`watch`), despacho loopback com política anti-SSRF (`dispatch`), fechamento coordenado de PRs com cross-reference mútua (`record-pr`, `pr-links`) e retomada determinística (`resume-hint`), além das suítes `tests/harness/test_spec_sync.py` e `tests/harness/test_spec_sync_antigravity.py`.

### Alterado

- **Skills e paridade nos exportadores:** enriquece cirurgicamente `spec-driven`, `cross-repo-handoff`, `git-worktree-flow` e `specs` (`progress.md`) mantendo exatamente `44` skills e `CORE_SKILL_NAMES` inalterados, e estende `tools/export_claude.py` e `tools/export_openbot.py` com `_adapt_spec_sync_py` (`_must_replace`), traduções de prosa/caminhos e bloqueio case-insensitive de vazamentos entre plataformas.
- **Bump sincronizado para `0.12.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `README.md`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `scripts/harness/doctor.py` (`KIT_VERSION`) e `CHANGELOG.md`, com atualização da baseline de integridade (`harness/baseline.json`, ADR-0014).

## [0.11.0] - 2026-12-19

### Adicionado

- **Suporte a `modelo leve` leve em `invoke_subagent` ([ADR-0053](docs/adr/0053-gemini-helium-in-invoke-subagent.md)):** atualiza `_is_light_antigravity` em `scripts/harness/guards.py` para aceitar `gemini-helium-low/medium/high`, `modelo leve (Low/Medium/High)` e `gemini-4-helium-*` em `invoke_subagent` (`self`, `research`, `researcher` e `implementer`), mantendo o bloqueio estrito de `xhigh`, `extra`, `inherit` (salvo escalada de `implementer`) e modelos pesados, com testes determinísticos em `tests/harness/test_guards.py`.

### Alterado

- **Mensagens de bloqueio, documentação e bump sincronizado para `0.11.0`:** atualiza as mensagens orientativas de `invoke_subagent`, `docs/agent-setup.md`, `README.md`, `tools/export_claude.py`, `tools/export_openbot.py`, `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `harness/baseline.json` e `CHANGELOG.md`.

## [0.10.0] - 2026-12-19

### Adicionado

- **Gates offline `stdlib-only` e validação real de specs ([ADR-0052](docs/adr/0052-post-audit-hardening-controls.md)):** adiciona o gate `py-alembic` (`check_alembic_migrations.py`) no pack `python`, o gate `github-workflows-lint` (`check_github_workflows.py`) no pack `github` e a validação do marcador real `VEREDITO: PASS` em `validate_spec.py` (espelhada em `plugin/scripts/validate_spec.py`, com `LEGACY_EXEMPT_SPECS` congelada nas 4 specs legadas).

### Alterado

- **Hardening de regras, skills e configuração:** atualiza diretrizes com fixtures brutas anonimizadas, Tailwind v4 `@layer components` e smoke visual Playwright (`1280x800` e `390x844`), checklist operacional Terraform com `tf-format` opt-in, inventário `app.routes` em Web-BFF, sidecars `.sha256` dinâmicos e `COPY` de `contracts/*.schema.json`, além de override Node monorepo em `harness.toml`.
- **Bump sincronizado para `0.10.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

### Corrigido

- **Guarda Terraform e linters offline:** elimina falso positivo de `plan.json` fora de contexto Terraform em `terraform_guard.py` (com propagação de `effective_cwd`/`git show <ref>:`/`env -C` corrigida em `_skip_wrappers` e detecção de globs/subshell), fecha bypasses de *flow mapping*, case-sensitivity e permissões em `check_github_workflows.py`, e detecta ciclos desconexos em `check_alembic_migrations.py`.

## [0.9.0] - 2026-12-18

### Adicionado

- **Suporte a `modelo leve` e trava de esforço em `/swarm` ([ADR-0051](docs/adr/0051-gemini-helium-routing-and-guard-evolution.md)):** suporte a `gemini-helium-*` (até `high`) e bloqueio de variantes `extra` e `xhigh` na guarda `subagent_routing` (`scripts/harness/guards.py`), com atualização das mensagens orientativas sem ecoar `event.content`.
- **Frontmatter nativo `model:` e validação `AGENT_MODELS`:** declaração explícita de `model:` nos 4 subagentes de tier fixo (`researcher` -> `haiku`; `planner`, `code-reviewer` e `security-auditor` -> `inherit`) e validação estática em `scripts/harness/check_structure.py` (permitindo omissão de `model:` em `implementer.md` para escalonamento dinâmico).

### Alterado

- **Evolução de governança para Roteamento de Modelos:** atualização das regras, skills e documentação para Roteamento de Modelos (`modelo leve` e consciência de limites do `sessão única` com revisão independente obrigatória via `code-reviewer` + `security-auditor` no Tier 2), acompanhada de traduções contextuais nos exportadores `tools/export_claude.py` e `tools/export_openbot.py`.
- **Bump sincronizado para `0.9.0`:** atualizado em `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

### Corrigido

- **Validação de porta HTTPS padrão explícita `:443`:** correção em `_is_allowed_https_host_port` (`tools/fetch_antigravity_changelog.py`) para aceitar a porta padrão `:443` nos hosts HTTPS permitidos do coletor de changelog.

## [0.8.0] - 2026-12-16

### Adicionado

- **Suporte ao campo `fullyIdle` no payload do hook `Stop` ([ADR-0050](docs/adr/0050-stop-hook-fully-idle-gate.md)):** extração tipada de `fully_idle` em `scripts/harness/payload.py` (`data.get("fullyIdle") is not False`) e documentação do campo na tabela do evento `Stop` em `docs/agent-setup.md`.

### Corrigido

- **Gate fail-safe `fullyIdle` no hook `Stop` ([ADR-0050](docs/adr/0050-stop-hook-fully-idle-gate.md)):**
  - `scripts/harness/hook.py:handle_stop`: retorno antecipado de `{"decision": "stop"}` quando `fullyIdle` é estritamente `false` (após `tamper_fn` e `TERMINAL_REASONS`) sem executar `has_changes_fn`/`verify_fn` e preservando `mutated-<sid>.flag` e `stop-<sid>.count` até o `Stop` final.
  - Paridade no exportador Claude Code (`tools/export_claude.py`): adaptação de `_adapt_payload_py` e `_adapt_hook_py` para propagar `fully_idle`, retornar `Response(0)` vazio em `fullyIdle=false` preservando os arquivos de estado e condicionar o reset do contador a `continuation_active is False and fully_idle`.

### Alterado

- **Diretriz operacional:** orientação explícita para uso de `NotificationTimeoutSeconds` em comandos longos (incluindo Windows/PowerShell) em `plugin/rules/behavior.md`.
- **Bump sincronizado para `0.8.0`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md`, `uv.lock` e `CHANGELOG.md`.

## [0.7.0] - 2026-12-15

### Adicionado

- **Pack `release-craft` e skills de governança de entrega ([ADR-0048](docs/adr/0048-release-craft-pack-and-product-video-skill.md)):** novo pack opt-in `ci` em `harness/packs/release-craft/` com regra `rules/release-craft.md`, gate `changelog-sanity` (`stdlib-only`), detecção automática via `CHANGELOG.md` mantendo Perfil `1` e as skills `conventional-commits-pr` e `changelog-patch-notes`.
- **Trava determinística de paridade e bump de versão ([ADR-0049](docs/adr/0049-release-version-bump-gate.md)):** extensão `stdlib-only` de `check_changelog.py` com `--check-version-sync` (paridade entre o topo de `CHANGELOG.md` e todos os manifestos presentes, teto de `1048576` bytes) e `--require-bump` (exige `MINOR` para `feat`/breaking/novo pack-skill-agente e `PATCH` para `fix` de produto ou edição de `CHANGELOG.md`), acoplada aos gates `changelog-version-sync` / `release-version-bump` (`harness.toml`), `changelog-sanity` / `version-bump` (`release-craft/pack.toml`) e `.github/workflows/ci.yml` (`fetch-depth: 0`).
- **Skill universal `product-video-tutorial` em 2 camadas (`41` -> `44` skills):** fluxo determinístico em 2 estágios (`--mode draft` gratuito com `edge-tts WordBoundary` -> gate humano -> `--mode studio` Vertex AI Dual-Client ADC), física Fitts, `Arrival-Anchored at_word`, digitação *in-page*, guarda síncrona LIFO Top Layer, auto-dismiss `rAF`, Modo B Patch Note, composição FFmpeg `2:3` + doca `libass`, Log-Domain Ducking `-14,0 LUFS / <= -1,0 dBTP` e adapters multi-superfície (`React/SPA`, `Streamlit`, `Power BI`) sob perfil declarativo `.video-harness/` (W3C DTCG `2025.10`), composta com `changelog-patch-notes`.
- **Campo opcional `external_requirements` no catálogo (`scripts/harness/config.py`, `scripts/harness/catalog.py`, `docs/CATALOG.md`):** declaração de pré-requisitos externos no `harness/catalog.toml` exibida em `--catalog` (JSON/texto) mantendo `doctor.py` 100% offline.

### Alterado

- **Bump sincronizado para `0.7.0`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

## [0.6.2] - 2026-12-15

### Corrigido

- **Auditoria Claude e Windows (`#38`–`#46`, [ADR-0047](docs/adr/0047-claude-audit-guards-gates-and-bi-pbip-hardening.md)):**
  - Gates rápidos e scanners (`#38`, `#45`): otimização de listagem de candidatos via `git` em `check_controls.py` e `check_secrets.py`, além de redução de falsos positivos em `check_secrets.py`, `plugin/scripts/check_secrets.py` e `check_untrusted.py`.
  - `privileged_config` e `export_claude.py` (`#39`): liberação de diretórios operacionais do Claude (`plans/`, `projects/`) e comandos `git` / loops `for` somente leitura.
  - `harness_integrity` (`#40`): permissão a `sed` somente leitura (sem `-i`) e `git config --get`/`--list`.
  - `subagent_routing` (`#41`): permissão ao subagente `Explore` sem parâmetro `model` explícito.
  - `git_workflow` e `dangerous_shell` (`#42`, `#43`): suporte a `git merge --ff-only`, atribuições estáticas de variáveis usadas em `cd` e comandos `rm -rf` seguros.
  - Hooks e subprocessos no Windows (`#44`): UTF-8 forçado e stdio resiliente a `cp1252` em `scripts/harness/hook.py` e `scripts/harness/verify.py`.
  - Pack `bi-pbip` (`#46`): escopo do gate rápido `pbip-sanity` restrito aos arquivos alterados no Git em `harness/packs/bi-pbip/pack.toml` e `check_pbip_sanity.py`.
- **Bump sincronizado para `0.6.2`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

## [0.6.1] - 2026-12-15

### Corrigido

- **Auditoria empírica (#26–#35, [ADR-0046](docs/adr/0046-session-audit-guard-hook-and-worktree-hardening.md)):**
  - `subagent_routing` (`#26`): suporte aos identificadores reais leves/médios do `/swarm` (`gemini-4-hydrogen-*`, `gemini-4-neon-low/medium`, `claude-sonnet-5-5-low/medium`).
  - `Stop` hook (`#27`): escopo de `fast_verify` restrito a sessões com mutação efetiva (evitando bloqueio em subagentes somente leitura e Q&A) e teto de 1 tentativa automática para `HARNESS CONFIG INVALID`.
  - `init.py` (`#28`): permissão a worktrees Git válidas sob `~/.claude/claude/worktrees/` mantendo proteção estrita a `~/.claude/` e dica de `--force` em `--dry-run`.
  - `secret_in_write` (`#29`): regras genéricas suprimidas em `send_message`/`post_message`/`exit_plan_mode` (mantendo credenciais de alta confiança), exclusão de ferramentas puras de UI em `payload.py` e aceitação de mocks sintéticos explícitos nas regras genéricas.
  - `privileged_config` (`#30`): liberação de scripts de plugin sob `~/.claude/`, cmdlets PowerShell read-only (`Get-ChildItem`, `Test-Path`, `Get-Item`), `python -c` sem escrita e `git add`/`checkout`/`restore` de `harness/baseline.json`.
  - Parser shell e guardas (`#31`): tratamento de `ValueError` em `exfil_url`, interpolações `$($_.Prop)` em `_inline_subshells`, checagens de metadado (`Test-Path`, `git status`/`check-ignore`/`ls-files`) em `sensitive_file` e smoke tests HTTP em loopback sem upload/pipe em `data_egress`.
  - `terraform_guard` (`#32`): suporte a here-strings PowerShell (`@"..."@`, `@'...'@`), interpolações simples, `-Exclude`, `Test-Path` / `git check-ignore` / `ls-files` / `status` e `terraform state list`.
  - Gates e worktrees (`#33`): `PYTHONDONTWRITEBYTECODE=1` em `verify.py`, fallback de `uv run` sob `FileNotFoundError`/`PermissionError`, diagnósticos de `.terraform/` e `node_modules/` ausentes e auto-descoberta de `**/tests` em `check_test_determinism.py`.
  - `git_workflow` (`#34`): permissão a `git pull --ff-only` em `main`/`master`, aviso offline de defasagem contra `origin/main` no `SessionStart` e atualização da skill `git-worktree-flow`.
  - DX do plugin e scanners (`#35`): limite de 3 `suggestedPrompts` em `plugin/plugin.json`, exclusão de `.tmp.driveupload` em `check_untrusted.py` e endurecimento dos contratos de subagentes e skills.

## [0.6.0] - 2026-12-13

### Adicionado

- **Pack `api-contracts` e gate `contract-hashes` ([ADR-0045](docs/adr/0045-api-contracts-pack-and-multi-repo-ecosystem.md)):** novo pack em `harness/packs/api-contracts/` com regra escopada `trigger: glob` (`contracts/**`, `schemas/**`, `**/openapi*.json`, `**/openapi*.yaml`), scanner `stdlib-only` + `check_secrets` (`check_contract_hashes.py`) para validação LF-normalizada de sidecars `.sha256` (incluindo `--write` protegido por ancestral `.git`) e detecção automática em `scripts/harness/catalog.py`.
- **Manifesto multi-repositório `[ecosystem]` (`scripts/harness/config.py`, `scripts/harness/doctor.py`, `harness/templates/harness.toml`):** suporte declarativo opcional a `name`, `role` (`producer`, `consumer`, `peer`), `peers` e `contracts`, com check condicional `ecosystem` em `doctor.py` sem alterar `scripts/harness/cli.py`.
- **5 novas skills sob demanda (`36` -> `41` skills):**
  - Constelação `api-contracts`: `json-schema-cross-repo`, `openapi-contract-first` e `cross-repo-handoff`.
  - Standalone: `postgres-ci-integration` (PostgreSQL/`pgvector`/`Alembic`/Outbox/Neon) e `playwright-edge-synthetic` (`bypassCSP: false`, `page.clock`, `APIRequestContext`, `@smoke`).

### Alterado

- **Orquestração cross-repo e canários (`plugin/skills/pipeline-ci-cd/SKILL.md`):** adicionadas diretrizes para tokens efêmeros via GitHub App (`actions/create-github-app-token`), verificação síncrona de contrato do consumidor em PRs do produtor e promoção via revisões canário zero-tráfego / canais de preview REST com preservação de cabeçalhos CSP/HSTS.
- **Bump sincronizado para `0.6.0`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_claude.py`, `tools/export_openbot.py`, `README.md`, `docs/CATALOG.md`, `INSTALL_WITH_AGENT.md` e `CHANGELOG.md`.

## [0.5.1] - 2026-12-12

### Adicionado

- **Escopo `[determinism]` em `harness.toml` ([ADR-0044](docs/adr/0044-determinism-scope-and-firebase-bff-session.md)):** suporte a `include` e `exempt_paths` em `scripts/harness/config.py`, `harness/templates/harness.toml` e `harness/packs/python/scripts/check_test_determinism.py` (`stdlib-only`), com fallback `tests/` quando `include` estiver vazio e `HARNESS CONFIG INVALID` (exit `2`) em configuração inválida.

### Alterado

- **Ativação de `py-determinism` em monorepos (`harness/packs/python/pack.toml`):** `requires_glob` ampliado para `"**/test_*.py"`.
- **Camadas de teste e `pytest-asyncio` (`plugin/rules/testing.md`, `harness/packs/python/rules/python.md`, `plugin/skills/write-tests/SKILL.md`):** isolamento declarativo de `integration_db`, `live` e `e2e/` fora do `verify.py` offline, configuração `asyncio_default_fixture_loop_scope = "session"` / `asyncio_default_test_loop_scope = "session"` e sincronização com `asyncio.Event`.
- **Condição de contorno `__session` no BFF (`harness/packs/web-bff/rules/web-bff.md`, `plugin/skills/auth-bff-oauth/SKILL.md`):** preserva `__Host-` como padrão primário e documenta `__session` *host-only* (`Path=/`, sem `Domain`, `HttpOnly; Secure; SameSite=Lax`), `Cache-Control: private, no-store` em `/api/**` e validação fail-closed de `X-Forwarded-Host` contra `ALLOWED_PUBLIC_HOSTS` e `PUBLIC_ORIGIN` sob rewrites do Firebase Hosting.
- **Bump sincronizado para `0.5.1`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

## [0.5.0] - 2026-12-12

### Adicionado

- **Manifesto declarativo e recomendação determinística (`harness/catalog.toml`, `scripts/harness/catalog.py`, [ADR-0042](docs/adr/0042-modular-core-and-catalog-manifest.md), [ADR-0043](docs/adr/0043-granular-cli-pack-split-and-agent-first-install.md)):** listagem de perfis, packs e skills (`--catalog`) e inspeção somente leitura de sinais do alvo (`--recommend --target <path> --json`), recusando symlinks e limitando leituras a `262144` bytes.
- **CLI granular e preservação em upgrade (`scripts/harness/init.py`, `scripts/harness/doctor.py`):** suporte a `--profile 1|2|3`, `--skills`, `--exclude-skills`, `--sync-config`, `--catalog`, `--recommend` e `--json`, fechamento transitivo de `requires_skills`, preservação de `[project].profile`, `[packs].enabled` e `[skills].enabled` em `harness.toml` existentes e validação em `doctor.py` (`selected-skills`).
- **Novos packs coesos e nova skill (`13` packs, `36` skills):** criação de `web-bff` (`rules/web-bff.md` com controles `__Host-`, `HttpOnly; Secure; SameSite=Lax`, CSRF e proibição de `localStorage`), `azure-cloud` (`azure-architect`, `entra-fabric-oidc`), `data-contracts` (`data-contracts-odcs`, `schema-drift-gatekeeper`) e da skill `dataops-ci-cd` (`regime = "standalone"`).
- **Onboarding Agent-First e wrapper multi-dialeto (`INSTALL_WITH_AGENT.md`, `docs/CATALOG.md`, `tools/install.py`):** guia de instalação em 1 prompt, catálogo legível sincronizado com `harness/catalog.toml` e wrapper `--dialect <claude|claude|openbot>` na fonte canônica.

### Alterado

- **Núcleo modular e Core Bundle enxuto ([ADR-0042](docs/adr/0042-modular-core-and-catalog-manifest.md)):** purificação das 4 regras core (`security.md`, `ai-security.md`, `behavior.md`, `testing.md`), transição de `chatbot-agents.md` para `trigger: model_decision` e redução de `CORE_SKILLS` de `10` para `6` skills universais (`spec-fast-track`, `spec-driven`, `review`, `fix-bug`, `write-tests`, `git-worktree-flow`).
- **Fatoração de packs e universalização de CI/CD (`[ADR-0043](docs/adr/0043-granular-cli-pack-split-and-agent-first-install.md)`):** `web-ui`, `terraform`, `data-engineering`, `ai-engineering`, `research-guard` e `github` separados de subdomínios acoplados; `pipeline-ci-cd` e `github-architect` universalizados para GitHub Actions/OIDC/SHA-40.
- **Worktree opcional (`scripts/harness/guards.py`, [ADR-0039](docs/adr/0039-optional-worktree.md)):** a guarda `git_workflow` deixa de exigir `git worktree` vinculada. Edição, `commit`, subcomandos de histórico e `push` passam a ser permitidos no checkout principal em branch de feature; `main`/`master` continuam bloqueadas em qualquer checkout e worktrees (`../wt-*`, `.claude/worktrees/`, `~/.claude/claude/worktrees/`) seguem funcionando como antes. Regras, skill `git-worktree-flow` e documentação atualizadas.
- **Bump sincronizado para `0.5.0`:** atualizado em `pyproject.toml`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `tools/_claude_templates.py`, `tools/export_openbot.py`, `README.md` e `CHANGELOG.md`.

## [0.4.0] - 2026-12-01

### Adicionado

- **Kit local 100% standalone (`scripts/harness/init.py`):** projeção autossuficiente do Core Bundle (`4` regras, `5` subagentes e `10` skills de workflow) mantendo as três camadas de contexto do ADR-0016 diretamente no repositório consumidor, sem dependência de instalação global.
- **Packs declarativos (`scripts/harness/config.py`, `harness/packs/`):** suporte às chaves opcionais `skills` e `agents` em `pack.toml`, validação condicional quando `plugin/plugin.json` está presente, deduplicação de skills compartilhadas em `init.py` e bloqueio de path traversal/symlinks.
- **Novos packs e catálogo declarativo:** adição de `ai-engineering` (`claude-architect`, `mcp-governance`, `secure-rag-design`, `create-specialist`) e `github` (`github-architect`, `pipeline-ci-cd`), além da integração declarativa de `terraform` (`azure-architect`, `terraform-iac`, `entra-fabric-oidc`), totalizando 9 packs suportados.
- **Diagnóstico e integridade (`scripts/harness/doctor.py`, `scripts/harness/check_structure.py`):** `KIT_VERSION = "0.4.0"`, novos checks `check_version` e `check_core_bundle`, validação de `skills` e `agents` de packs habilitados e reconhecimento de agentes `kit-owned` em `local_agent_collisions` preservando bloqueio a nomes reservados e colisões não declaradas.
- **Paridade standalone na transpilação Claude (`ai-harness-claude`):** exportação standalone para `.claude/{rules,agents,skills,settings.json}`, adaptação de `harness-setup` e `adocao.md` e execução end-to-end isolada sem `~/.claude/`.
- **Documentação open source e ADR-0038:** criação de `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md` (no repositório canônico e no espelho Claude) e [`docs/adr/0038-standalone-kit-and-opensource-packaging.md`](docs/adr/0038-standalone-kit-and-opensource-packaging.md).

### Alterado

- Bump sincronizado para `0.4.0` em `pyproject.toml`, `plugin/plugin.json`, manifestos Claude e `scripts/harness/doctor.py`.
- Atualização de `harness/templates/CLAUDE.md`, `plugin/skills/harness-setup/SKILL.md` e `plugin/skills/harness-setup/resources/adocao.md` para o modo standalone único e os 9 packs.
- Higienização de descrições públicas em manifestos e documentação para linguagem neutra open source.

### Removido

- Remoção do modo `hybrid` em `scripts/harness/init.py`.
- Remoção da skill pessoal legada de `plugin/skills/`.

## [0.3.0] - 2026-11-23

### Adicionado

- Baseline pública inicial conforme [`docs/adr/0026-public-release-sanitization-and-hashed-leak-terms.md`](docs/adr/0026-public-release-sanitization-and-hashed-leak-terms.md).
- Inclusão da licença MIT (`LICENSE`) na raiz e no exportador Claude Code.
- Detecção de termos privados por digests SHA-256 (`PRIVATE_TOKEN_HASHES`) em `scripts/harness/check_structure.py`.
- Alinhamento inicial de versionamento `0.3.0` entre pacote e manifestos de exportação.
