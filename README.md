# ai-harness

Harness de engenharia de software open source para **Claude Code** (IDE e CLI/2.0), versão **0.26.0** ([CHANGELOG](CHANGELOG.md), licença [MIT](LICENSE)).

O `ai-harness` transforma qualquer repositório em um ambiente seguro e verificável para agentes: regras universais em PT-BR, skills de workflow, subagentes nativos, hooks de ciclo de vida, guardas de segurança em tempo real e gates determinísticos. A partir da v0.4.0, tudo isso é projetado **dentro do próprio repositório** por um único comando (`cli.py init` ou `ai-harness init` via `uvx`), sem depender de instalação global ([ADR-0038](docs/adr/0038-standalone-kit-and-opensource-packaging.md)).

> [!NOTE]
> Em runtime, todos os scripts do harness (`scripts/harness/`, `plugin/scripts/` e `harness/packs/`) dependem apenas da biblioteca padrão do Python (`>= 3.11`, `[project] dependencies = []`). Ferramentas como `pytest`, `ruff` e `pyright` são usadas apenas no desenvolvimento do próprio `ai-harness` via `uv`.

---

## O que mudou na v0.26.0

- **Runtime unificado e sensores *fail-closed* ([ADR-0075](docs/adr/0075-unified-multi-provider-repo.md)):** promove o protocolo extensível `DialectAdapter` em `scripts/harness/dialect.py`, `[project].providers` em `scripts/harness/config.py`, proteção `try/except BaseException` *fail-closed* em `PreToolUse` (`scripts/harness/hook.py`), proteção nativa de `~/.claude/`, `$CLAUDE_CONFIG_DIR` e `.claude/{.mcp.json,mcp.json,mcp_config.json}` em `scripts/harness/guards.py`, e suporte nativo em `scripts/harness/payload.py`, `scripts/harness/check_tamper.py`, `scripts/harness/check_structure.py` e `scripts/harness/doctor.py`, preservando `0` edições em `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)).
- **Transição em 2 ondas (Onda 1 — v0.26.0):** este espelho permanece operacional durante a Onda 1 enquanto novos consumidores podem adotar diretamente o repositório unificado.

## O que mudou na v0.25.0

- **Coletor determinístico de métricas de saúde para Code Gardening ([ADR-0074](docs/adr/0074-health-metrics-code-gardening.md)):** adiciona `scripts/harness/health_metrics.py` (`stdlib-only`, somente leitura, offline a `US$ 0,00`) e a seção opt-in `[gardening]` / `[gardening.baseline]` em `scripts/harness/config.py` e `harness/templates/harness.toml`, com contrato JSON `v1.0` estritamente `LLM01`-safe (`0` texto livre em `stdout`), flags `--zero-audit-skip`, `--check-baseline`, `--fail-on-expired-waiver` e `--sensor-report`, além da documentação atualizada em `plugin/skills/code-gardening/SKILL.md` e `plugin/skills/code-gardening/references/ci-finops-and-ratchet.md`.

## O que mudou na v0.24.1

- **Padrão do `implementer` em `sonnet`:** atualiza as diretrizes de governança (`plugin/rules/CLAUDE.md`, `plugin/rules/behavior.md`, `CLAUDE.md`, `harness/templates/CLAUDE.md`), o subagente `implementer` (preservando o frontmatter sem `model:` fixo e a escalada para `inherit` após 1ª falha de `verify --fast`), as skills `spec-driven` e `spec-fast-track` e `docs/harness-principles.md` para delegar tarefas fechadas ao `implementer` em `sonnet` mantendo `researcher` em `haiku` e a guarda `subagent_routing` (`ADR-0053`) inalterada, com tradução limpa para `sonnet` / `model: sonnet` na exportação para Claude Code.

## O que mudou na v0.24.0

- **Waivers temporários e *fail-closed* para o gate `py-audit` (`[[audit.exceptions]]`, [ADR-0072](docs/adr/0072-audit-deps-waivers.md)):** adiciona suporte declarativo a `[audit]` / `[[audit.exceptions]]` em `harness/templates/harness.toml` e `scripts/harness/config.py`, com validação estrita (`id` em allowlist `CVE-*`/`GHSA-*`/`PYSEC-*`, `reason >= 10` caracteres, `expires_at` em `"YYYY-MM-DD"` com validade inclusiva e teto de `90` dias, `package` PEP 503, `only_when_unfixed = true` por padrão e `adr` sob `docs/adr/`), execução JSON *fail-closed* em `harness/packs/python/scripts/audit_deps.py` (`AUDIT EXCEPTION` / `AUDIT EXCEPTION STALE`) e bloqueio automático assim que surgir versão corrigida publicada no PyPI.

## O que mudou na v0.23.0

- **Pack `databricks` (`16` packs), evolução Data & AI-First 2026 e multi-glob ([ADR-0068](docs/adr/0068-databricks-data-ai-first.md)):** adiciona o 16º pack `databricks` com o gate `stdlib-only` `dabs-sanity` (`check_dabs_sanity.py`), evolui `spark-antipatterns` para `.py`/Databricks Source/`.ipynb`/`.sql`, cria o gate `data-contracts-sanity` (`check_data_contracts.py` para ODCS v3.x e contratos híbridos), estende `requires_glob` em `verify.py` para padrões separados por vírgula e atualiza `8` skills + `2` regras acopladas de dados/MCP/RAG/setup.
- **Code Gardening neuro-simbólico, integridade de testes e agentes em CI ([ADR-0069](docs/adr/0069-code-gardening-and-test-integrity.md)):** adiciona a skill `standalone` `code-gardening`, o sensor `py-test-integrity` (`check_test_integrity.py`) contra sabotagem de testes (`skip`/`noqa`/`type: ignore` sem motivo, regressão de contagem e *Tests as Data* opt-in via `[test_integrity]`), e as regras `AGENT-CI-001`..`AGENT-CI-004` em `check_github_workflows.py` para workflows com agentes autônomos e FinOps (*Zero-Audit Skip*, tetos de turns/budget/timeout).
- **Skill `ai-first-pipelines` e sensor `check_ai_query_guard.py` ([ADR-0070](docs/adr/0070-ai-first-pipelines.md)):** adiciona a skill `standalone` `ai-first-pipelines` (arquitetura *Functional Core / Imperative Shell*, inferência em lote Databricks `ai_query`, FinOps pré-voo *fail-closed*, WAP e `OWASP LLM/ASI`) e o verificador estático `stdlib-only` `scripts/harness/check_ai_query_guard.py`.
- **Endurecimento de privacidade, MCP e FinOps de contexto ([ADR-0071](docs/adr/0071-privacy-context-and-mcp-hardening.md)):** adiciona `unkeyed-pii-hash` e `deprecated-fpe-mode` (`FF3`/`FF3-1`) em `check_code_risks.py`, diretivas de pseudonimização tipada (`<PERSON_1>`), risco `Vec2Text`, *hash pinning* SHA-256 do catálogo de ferramentas MCP, *URL Mode Elicitation* (`SEP-1036`), Regra da Polaridade e estabilidade de *Prompt Caching*, além de travas determinísticas `< 24000` bytes em `CLAUDE.md`/`CLAUDE.md` e validação estrita de `globs:`/`paths:` em `check_structure.py` e no exportador Claude, sincronizando o catálogo para **`16` packs** e **`52` skills** (`18` `standalone`).

## O que mudou na v0.22.0

- **Nova skill `standalone` `explainer-video` e catálogo com `50` skills ([ADR-0067](docs/adr/0067-explainer-video-skill.md)):**
  - **Vídeos explicativos editoriais `16:9` (`100%` Markdown):** cria `plugin/skills/explainer-video/SKILL.md` e `references/` (`editorial-stage-and-primitives.md`, `audio-capture-and-qa.md`) com palco `stage.html` `1920x972`, tokens W3C DTCG `2025.10`, captura Playwright `2x`, política Audio-First (`--mode draft` padrão `US$ 0,00` e opt-in `--mode studio` Vertex AI ADC), doca `libass` `1920x108` e masterização `-14,0 LUFS`.
  - **Roteamento cruzado e sincronização (`16` `standalone`):** separa formalmente `explainer-video` (sem UI viva gravável) de `product-video-tutorial` (UI real gravável) com `composes_with` recíproco em `harness/catalog.toml` sem `detect_hints` amplos, atualizando manifestos, documentação, exportador Claude e versão `0.22.0`.

## O que mudou na v0.21.0

- **Aposentadoria do exportador, dialeto e transporte OpenBot ([ADR-0066](docs/adr/0066-retire-openbot-exporter.md)):**
  - **Remoção *breaking* da superfície exclusiva OpenBot:** removidos export_openbot.py, _openbot_templates.py, openbot_dialect.py, sync-openbot.yml, o job `sync-openbot` de `.github/workflows/sync-mirrors.yml`, a opção `--dialect openbot` de `install.py`, o transporte `--transport openbot` de [plugin/scripts/spec_sync.py](plugin/scripts/spec_sync.py) e os testes/menções exclusivos em skills ativas, mantendo apenas os dialetos `claude` e `claude` e o espelho `sync-claude.yml`.
  - **Preservação dos recursos canônicos da [ADR-0028](docs/adr/0028-openbot-phase2-external-mode-and-portability.md):** mantidos `verify-app` (com testes migrados para `tests/harness/test_rule_content.py`), `pr-via-rest-api`, modo externo (`--repo-root` / `--config`), `check_secrets.py --diff`, o pack `bi-pbip`, as ADRs históricas (com [ADR-0027](docs/adr/0027-openbot-hookless-ci-and-dag-workflows.md) marcada `Superseded by ADR-0066`) e a limpeza legada de `dag_runner.py` em `scripts/harness/init.py`.

## O que mudou na v0.20.1

- **Upgrade limpo de consumidores legados e prevenção de `KeyError` em hooks aposentados:** `scripts/harness/dialect.py` passa a reconhecer os grupos de invocação aposentados pela [ADR-0065](docs/adr/0065-harness-performance-hooks-and-concurrency-isolation.md) (`RETIRED_TEMPLATE_GROUPS`) como `kit-owned`, permitindo que `cli.py init --force` remova ambos automaticamente em upgrades de consumidores `<= v0.19.x` (preservando hooks de terceiros em eventos de invocação e mantendo detecção em `check_tamper.py`), e `scripts/harness/check_structure.py` protege o acesso a `HOOK_EVENTS[event]` para reportar erro estruturado em vez de `KeyError` quando um evento aposentado ainda referencia `cli.py`.

## O que mudou na v0.20.0

- **Otimização de desempenho de CPU, gates, hooks e suíte `pytest` ([ADR-0065](docs/adr/0065-harness-performance-hooks-and-concurrency-isolation.md)):**
  - **Execução paralela e I/O reduzido em `verify.py` e sensores `stdlib`:** `scripts/harness/verify.py` passa a executar gates em paralelo (`--jobs N` / `HARNESS_VERIFY_JOBS`) com relatório determinístico, despacho direto para executáveis em `.venv` (com fallback para `uv run`), herança de `PYTHONDONTWRITEBYTECODE` e inventário compartilhado anti-spoofing `AI_HARNESS_FILE_INVENTORY` consumido por `check_secrets.py` (espelho byte-idêntico em `plugin/scripts/check_secrets.py`), `check_untrusted.py` e `check_code_risks.py`, além de otimizações em `check_structure.py`, `check_test_determinism.py` e cache de configuração em `scripts/harness/guards.py`.
  - **Latência de hooks, remoção de grupos *no-op* e isolamento em `/swarm`:** `scripts/harness/hook.py` adota importação preguiçosa de `guards`, fast-path zero-git em `resolve_stop_root` e lockfile atômico `verify-<repo_sha16>.lock` em `fast_verify`; o kit remove os grupos *no-op* de invocação (`dialect.TEMPLATE_GROUPS` / `dialect.RENDERED_EVENTS`) mantendo compatibilidade para terceiros em `dialect.KNOWN_EVENTS`; refinamento de [ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md) em `scripts/harness/cli.py` isola snapshots por repositório e limpa journals expirados de outras sessões preservando recusa *fail-closed*; higiene `pytest` (`tmp_path_retention_policy = "failed"`, marcador `integration`, fixture compartilhada de sessão para exportação e execução in-process de casos repetitivos).

## O que mudou na v0.19.2

- **Resolução de workspace, diagnóstico `VALIDATOR_UNSUPPORTED` e endurecimento do `spec-board-mcp`:** `spec-board-mcp` passa a resolver a raiz na ordem `--workspace` → `SPEC_BOARD_WORKSPACE` → `CLAUDE_PROJECT_DIR` → `process.cwd()` (com `.trim()`), exibe `Workspace: <raiz>` no resumo, no painel (`data-testid="workspace-root"`) e em todos os erros, detecta validadores legados sem `--json` devolvendo `VALIDATOR_UNSUPPORTED` com raiz, script encontrado e orientação de atualização (somente após falha de parse JSON `spec-state.v1` e com inspeção limitada anti-ReDoS), confina `validate_spec.py` ao workspace via `realpath`, usa apenas Python do sistema com allowlist mínima de variáveis de ambiente e atualiza `harness/mcp-catalog.toml` + `README.md` para exemplo de consumidor em escopo `user`.
- **Mensagem clara na guarda `privileged_config` ([ADR-0064](docs/adr/0064-privileged-guard-access-message.md)):** mantém inalterado o bloqueio de Python inline com `extra_args` referenciando `.mcp.json` ou arquivos privilegiados em `scripts/harness/guards.py`, corrigindo o motivo para `shell access/modification targeting privileged ...`.

## O que mudou na v0.19.1

- **Reescrita estrita de caminhos `<alvo>/.harness/` em `.md` e endurecimento de `check_structure.py` ([ADR-0063](docs/adr/0063-strict-dotdir-markdown-rewrite-and-structure-gate.md)):** `init.py` passa a reescrever caminhos `<alvo>/.harness/` (incluindo `harness/mcp-catalog.toml`, `harness/packs/` e `harness/baseline.json`) e, no dialeto Claude, `.claude/rules/{core,project}/` nos `.md` instalados preservando `scripts/harness/cli.py init`, `<ai-harness>/...`, `origin/main:...` e citações legadas em `adocao.md`; o `CLAUDE.md` global do plugin (`<espelho>/plugin/rules/CLAUDE.md`) reconhece ambos os layouts (`verify.py`); `check_structure.py` remove a tolerância `_dotdir_equivalent_exists` e passa a reprovar caminhos legados em `.md` `kit-owned` de consumidores `<alvo>/.harness/`.
- **Migração seletiva de `anti-patterns.md` (Opção A) e baseline PBIP (`K-02`/`K-03`):** o exportador Claude atualiza `paths:` apenas na migração flat→project com entrada única igual ao filtro legado plano (`anti-patterns.md` fora de `project/`, preservando filtros customizados como `projetos-power-bi` e emitindo apenas `WARNING:` se já migrado pós-`v0.18.0`); `init.py` migra `<alvo>/harness/pbip-sanity-baseline.json` atomicamente sem sobrescrever nem apagar legado divergente, e `check_pbip_sanity.py` mantém fallback somente leitura com aviso em `stderr` (`--write-baseline` sempre em `<alvo>/.harness/`).

## O que mudou na v0.19.0

- **Catálogo MCP declarativo, recomendação opt-in e auditoria passiva ([ADR-0062](docs/adr/0062-mcp-catalog-and-spec-board.md)):** adiciona `harness/mcp-catalog.toml` (11 servidores curados *First-Party First*), `scripts/harness/mcp_catalog.py` (`stdlib-only`, compatível com `<alvo>/.harness/` e `harness/`), recomendações `recommended_mcps` + `trifecta_audit` em `cli.py init --recommend --json` sem escrita de configurações MCP (`MCP09`), projeção de `<alvo>/.harness/mcp-catalog.toml` em `init.py`, gate estático `check_mcp_catalog` em `check_structure.py` e auditoria passiva offline (`--include-user-mcp`) em `doctor.py`.
- **Núcleo `spec-state.v1` cross-repo e pacote companheiro `spec-board-mcp` (`v0.4.0`):** `validate_spec.py --json` emite estado estruturado das specs (fases, dupla trava `sensor`/`human`, tarefas `[-]`/`[x]`/`[ ]`, `executor`/`waitingHuman`, `riskTier` *fail-closed* `P1..P5`, `crossRepo`, `handoffOrigin`/`peerSpec` e `sync` offline), alimentando o servidor MCP `stdio` isolado `packages/spec-board-mcp/` (UI `v0.4.0` single-file `ui://spec-board/app.html` Carbon Neutro Dark/Light + Okabe-Ito WCAG 2.2 AA, 22 ícones Duotone SVG, DAG interativo `swimlanes`/`compact`, 4 abas + atalhos `1`–`4`, auto-poll `2000ms` por `snapshotSignature` sob CSP *default-deny*, excluído das exportações e validado pelo gate `spec-board-mcp`).

## O que mudou na v0.18.0

- **Layout consolidado `<alvo>/.harness/` para repositórios consumidores ([ADR-0061](docs/adr/0061-harness-dotdir-layout.md)):** `cli.py init` passa a projetar toda a infraestrutura do kit sob `<alvo>/.harness/` (`config.toml`, `core.toml`, `baseline.json`, `catalog.toml`, `runtime/` sem `init.py`/`catalog.py` e `packs/<pack>/` sem `rules/` duplicado), mantendo `scripts/harness/`, `harness/`, `harness.toml` e `plugin/` intactos na fonte canônica e detectando o layout dinamicamente via `Layout` em `scripts/harness/config.py`.
- **Migração segura por allowlist e paridade nos 3 dialetos:** migra consumidores legados preservando comentários de `harness.toml` -> `<alvo>/.harness/config.toml` e hooks de terceiros, omitindo `docs/adr/0000-template.md` no Perfil 1, organizando `.claude/rules/{core,packs,project}/` recursivamente com hooks ancorados em `${CLAUDE_PROJECT_DIR}/.harness/...`, atualizando o workflow OpenBot para `<alvo>/.harness/runtime/`, adicionando `--exclude .harness` nos gates `ruff` do pack `python` e sincronizando a versão para `0.18.0`.

## O que mudou na v0.17.0

- **Aposentadoria dos `5` especialistas globais e catálogo com `49` skills / `5` subagentes ([ADR-0060](docs/adr/0060-retire-global-specialist-agents.md)):** remove os `5` subagentes especialistas globais (`*-architect`) de `plugin/agents/` e `GLOBAL_AGENT_NAMES`, cria as skills de constelação `azure-terraform-waf` e `anthropic-claude-api` (`24` `constellation`, `15` `standalone`), migra sem perda técnica os conteúdos exclusivos para `medallion-lakeflow`, `spark-delta-optimization`, `dataops-ci-cd`, `powerbi-pbip-tmdl` e `pipeline-ci-cd` com subpastas `references/`, e adiciona/atualiza `7` regras de packs com ponteiros explícitos.
- **Especialistas locais e paridade nos exportadores:** reorienta `create-specialist` exclusivamente para `.claude/agents/<dominio>-architect.md` (sem exigir `[agents].allow_override`), atualiza exportadores Claude Code e OpenBot para `49` skills, `5` subagentes e versão `0.17.0`.

## O que mudou na v0.16.0

- **Fluxo multi-repositório de auditoria e entrega ([ADR-0059](docs/adr/0059-ecosystem-audit-and-delivery-workflow.md)):** adiciona [plugin/scripts/ecosystem_ops.py](plugin/scripts/ecosystem_ops.py) (`stdlib-only`: `gh-issues` com `--gh-user` em memória e sanitização `[UNTRUSTED-GITHUB-DATA]`/anti-EchoLeak/`[REDACTED]`, `git-parity` somente leitura, `batch-plan` com detecção de *hotspots* *single-writer* e ordem topológica, e `cleanup-worktrees` com `--dry-run` padrão) e as 2 skills `standalone` `ecosystem-audit-triage` e `ecosystem-delivery-orchestrator`.
- **Catálogo (`47` skills / `15` `standalone`) e paridade nos exportadores:** registra ambas em `harness/catalog.toml` com detecção exclusiva por `<alvo>/docs/context/ecosystem-contracts.md` (`CORE_SKILL_NAMES` intacto em `6`), sincroniza `plugin/rules/CLAUDE.md`, `harness-setup`, `plugin/plugin.json`, `docs/CATALOG.md` e `README.md`, e atualiza os exportadores Claude Code e OpenBot para a versão `0.16.0` sem vazamentos.

## O que mudou na v0.15.1

- **Transporte nativo Claude Desktop no `spec_sync.py` (`desktop_session`) com fallback CLI:** `dispatch --transport claude` passa a emitir o bloco sanitizado `desktop_session` (`initiation: "user_asked"`, `title`, `name`, `context: "fresh"`, `target_repo`, `cwd`, `use_worktree: true`, `wake_when_done: true`, `prompt` e `background >= 80` caracteres sem segredos ou código-fonte), preservando `"command": "claude --print ..."` e `resume-hint` (`claude --resume <session_id>` + `SendMessage(to=local_...)` quando aplicável).
- **Tradução das skills `spec-driven` e `cross-repo-handoff` e promoção *in-place*:** prioriza `ToolSearch` + `mcp__ccd_session__start_session` / `SendMessage` (`local_<uuid>`) com fallback automático para CLI puro, adiciona guardrails `LLM01` (`conferido_por_esta_sessao: false` + `spec_sync.py parity`) e anti-perda de worktree (proibindo `mcp__ccd_session_mgmt__archive_session` antes de confirmação explícita pós-push/PR/merge), além da diretiva de promoção *in-place* de specs em `plugin/skills/spec-driven/SKILL.md` e bump sincronizado para `0.15.1`.

## O que mudou na v0.14.0

- **Specs cross-repo híbridas/federadas, Selagem JCS em Dois Tempos e `--risk-tier` *fail-closed* ([ADR-0058](docs/adr/0058-cross-repo-spec-and-human-dag.md)):** evolui `[ecosystem]` em `scripts/harness/config.py` e `scripts/harness/doctor.py` (`.spec-lock.json`); adiciona em `scripts/harness/validate_spec.py` (espelho byte-idêntico em `plugin/scripts/validate_spec.py`) esquemas `spec.meta.json` / `.spec-lock.json`, digest canônico `stdlib-only` `jcs-sha256-v1`, `--emit-handoff` (`<= 1500` tokens sem caminhos locais/EchoLeak), `--seal-lock`, proteção contra drift de índice gerado e classificador `--risk-tier` (`TIER_1_HOTL` apenas para consumidor confinado ou `rollout` pós-canário com `P1..P5` verdes).
- **Runtime enxuto no `spec_sync.py` e nós humanos `- _Executor: humano_` (`WAITING_HUMAN`):** integra `--spec-meta` e `--contract-digest` em [plugin/scripts/spec_sync.py](plugin/scripts/spec_sync.py) mantendo esquema v1; introduz `Task.executor`, guarda de sincronia de tarefas `[x]` e pausa explícita `WAITING_HUMAN` (exit code `3` no DAG OpenBot sem consumir retentativas anti-loop), com diretivas inline em `spec-driven`, `cross-repo-handoff`, subagentes e bump sincronizado para `0.14.0` nos manifestos e exportadores Claude Code / OpenBot.

## O que mudou na v0.13.0

- **Skill `frontend-visual-craft` e endurecimento do pack `web-ui` ([ADR-0056](docs/adr/0056-frontend-visual-craft-skill-and-web-ui-hardening.md)):** adiciona a skill de constelação `frontend-visual-craft` (6 pilares objetivos de composição por formato, tipografia fluida segura para zoom, corte de ornamentos não-interativos, paleta DTCG `oklch`/WCAG/Dark Mode, higiene de motion/copy sem `transition: all`, mídia própria e crítica visual em `1280x800` e `390x844` integrada a `verify-app` e `playwright-edge-synthetic` com guardas `LLM01`/`LLM02`) e uma ponte enxuta em `harness/packs/web-ui/rules/ui_ux_design.md`.
- **Catálogo (`45` skills / `22` `constellation`) e paridade nos exportadores:** registra `frontend-visual-craft` em `harness/packs/web-ui/pack.toml` e `harness/catalog.toml`, sincroniza `plugin/plugin.json`, `docs/CATALOG.md`, `README.md` e `harness-setup` para `45` skills e atualiza os exportadores Claude Code e OpenBot para a versão `0.13.0` sem vazamentos entre plataformas.

## O que mudou na v0.12.1

- **Motion Graphics nas skills de vídeo (`product-video-tutorial` e `changelog-patch-notes`):** incorpora núcleo de física M3E (*Spatial Springs* vs. *Effects Springs* `ζ = 1,0`, `transform-origin`, pico de SFX), motion graphics nativos HTML/CSS/SVG com fallback `PNG` estático, *stagger* de `4–6` frames, Bento Grids, Simplified UI (`SUI`), gráficos progressivos e SVG animado, mantendo exatamente `44` skills e `external_requirements` inalterado.
- **Módulos programáticos isolados, ritmo, Kit Multi-Cut e QA:** define matriz opcional de módulos externos (`Remotion`, `HyperFrames`/`Revideo`, `Mermaid`, `Manim CE`) exclusivamente em segmentos `CFR` isolados ou `.otio` (proibido sobrepor `VFR`), ritmo visual, acabamento `16 bpc`, `J-cuts`/`L-cuts`, Kit Multi-Cut (`16:9`, `9:16`, GIF `480p`) e `Teste Mudo` no Estágio 2 de QA, cobertos por testes determinísticos em `tests/harness/test_product_video_skill.py`.

## O que mudou na v0.12.0

- **Sincronização determinística entre sessões (`synced-spec-handoff`, [ADR-0054](docs/adr/0054-synced-spec-handoff-and-session-ledger.md)):** adiciona o utilitário `stdlib-only` [plugin/scripts/spec_sync.py](plugin/scripts/spec_sync.py) com Sync Ledger JSON local fora do Git, watcher zero-token compatível com `fullyIdle: false`, validação criptográfica em disco (`parity` -> `PARITY VALID`), despacho loopback com política anti-SSRF, fallback `resume-hint` e fechamento coordenado de PRs com cross-reference mútua.
- **Enriquecimento cirúrgico e paridade nos exportadores:** atualiza `spec-driven`, `cross-repo-handoff` e `git-worktree-flow` preservando exatamente 44 skills e o Core Bundle, com adaptação estrutural via `_must_replace` nos exportadores Claude Code e OpenBot e zero vazamentos entre plataformas.

## O que mudou na v0.11.0

- **Evolução da guarda `subagent_routing`:** amplia o suporte a modelos leves explícitos mantendo o bloqueio estrito de variantes `xhigh`/`extra`, `inherit` e modelos pesados.

## O que mudou na v0.10.0

- **Gates offline `stdlib-only` e validação real de `VEREDITO: PASS` ([ADR-0052](docs/adr/0052-post-audit-hardening-controls.md)):** adiciona `py-alembic` (`check_alembic_migrations.py`) e `github-workflows-lint` (`check_github_workflows.py`), além da verificação do marcador real `VEREDITO: PASS` em `validate_spec.py` (espelhada em `plugin/scripts/validate_spec.py`, com `LEGACY_EXEMPT_SPECS` congelada nas 4 specs legadas).
- **Hardening de regras e skills:** reforça fixtures brutas anonimizadas, Tailwind v4 `@layer components` e smoke visual Playwright (`1280x800`/`390x844`), checklist Terraform (`tf-format` opt-in), inventário `app.routes` Web-BFF, sidecars `.sha256` dinâmicos com `COPY` de `contracts/*.schema.json` e override Node monorepo em `harness.toml`.
- **Correções em guardas e linters offline:** elimina falsos positivos de `plan.json` em `terraform_guard.py` (`effective_cwd`/`git show <ref>:`/`env -C` em `_skip_wrappers` e globs/subshell), fecha bypasses de *flow mapping*/case-sensitivity/permissões em `check_github_workflows.py` e detecta ciclos desconexos em `check_alembic_migrations.py`.

## O que mudou na v0.9.0

- **Frontmatter nativo `model:` e validação `AGENT_MODELS`:** os 4 subagentes de tier fixo declaram o modelo no frontmatter (`researcher` em `haiku`; `planner`, `code-reviewer` e `security-auditor` em `inherit`), validados em `check_structure.py`, com tradução contextual nos exportadores.
- **Independência na revisão de Tier 2:** reforça que sessões no mesmo contexto não substituem a revisão independente (`code-reviewer` + `security-auditor`) no Tier 2.

## O que mudou na v0.8.0

- **Gate fail-safe `fullyIdle` no hook `Stop` ([ADR-0050](docs/adr/0050-stop-hook-fully-idle-gate.md)):** evita disparar `verify --fast` enquanto o agente aguarda *background tasks* ou subagentes (`fullyIdle: false`), preservando `mutated-<sid>.flag` e `stop-<sid>.count` até o `Stop` final, além de paridade no exportador Claude Code e diretriz para `NotificationTimeoutSeconds` em comandos longos.

## O que mudou na v0.7.0

- **Pack `release-craft` e Trava de Versionamento ([ADR-0048](docs/adr/0048-release-craft-pack-and-product-video-skill.md), [ADR-0049](docs/adr/0049-release-version-bump-gate.md)):** adiciona o pack opt-in `release-craft` (`conventional-commits-pr`, `changelog-patch-notes`) com detecção por `CHANGELOG.md` mantendo Perfil `1` e os gates `changelog-sanity` (`--check-version-sync`) e `version-bump` (`--require-bump`), impedindo entregas `feat`/`fix`/novos packs-skills sem atualização sincronizada de SemVer e manifestos (`KIT_VERSION = "0.7.0"`).
- **Skill universal `product-video-tutorial` em 2 camadas:** separa motor determinístico (`--mode draft` gratuito com `edge-tts WordBoundary` -> gate humano -> `--mode studio` Vertex AI ADC, Fitts, `Arrival-Anchored at_word`, FFmpeg `2:3` + doca `libass`, `-14,0 LUFS`) de adapters multi-superfície (`React/SPA`, `Streamlit`, `Power BI`) e perfil `.video-harness/` (W3C DTCG `2025.10`), composta com `changelog-patch-notes`.
- **Campo `external_requirements` no catálogo:** permite declarar dependências externas opcionais por skill em `harness/catalog.toml` (`--catalog` JSON/texto) mantendo `doctor.py` 100% offline.
- **15 packs coesos e 44 skills:** catálogo declarativo ampliado (`harness/catalog.toml`), com exportação validada para Claude Code e OpenBot.

---

## Como a arquitetura funciona

| Superfície | Origem no repo | Onde atua | O que entrega |
| :--- | :--- | :--- | :--- |
| **Kit Local (standalone)** | `scripts/harness/` + `harness/` + `plugin/` | Cada repositório alvo, via `cli.py init` | Core Bundle e packs em `<alvo>/.claude/`, hooks em `.claude/settings.json`, baseline `<alvo>/.harness/core.toml`, `<alvo>/.harness/runtime/` (`check_tamper.py` + `<alvo>/.harness/baseline.json`, `verify.py`) e config `<alvo>/.harness/config.toml` ([ADR-0061](docs/adr/0061-harness-dotdir-layout.md)). É o modo principal. |
| **Plugin Global (opcional)** | `plugin/` | `~/.claude/`, via `cli.py install-global` | Catálogo completo: regras universais, 52 skills, 5 subagentes e scripts auxiliares (`check_secrets.py`, `validate_spec.py`, `pr_via_rest_api.py`). **Não** injeta hooks globais nem altera configuração MCP. |

O `plugin/` é a fonte única do conteúdo: `init` copia dele apenas o Core Bundle e o que os packs escolhidos declaram, mantendo cada projeto enxuto. Não há sincronização automática entre repositórios por CI ou GitHub App; atualizar o kit é sempre uma reexecução explícita de `cli.py init --force`.

### Core Bundle (projetado em todo repositório)

| Tipo | Itens |
| :--- | :--- |
| Regras (`4`) | `security.md`, `ai-security.md`, `behavior.md`, `testing.md` |
| Subagentes (`5`) | `researcher`, `planner`, `implementer`, `code-reviewer`, `security-auditor` |
| Skills (`6`) | `spec-fast-track`, `spec-driven`, `review`, `fix-bug`, `write-tests`, `git-worktree-flow` |

As camadas de contexto da [ADR-0016](docs/adr/0016-repository-context-profiles.md) são preservadas no repositório consumidor: camada quente (`CLAUDE.md` + regras do projeto), morna (regras de packs + skills) e fria (subagentes, `docs/adr/` e `specs/`).

---

## Estrutura do repositório

| Caminho | Finalidade |
| :--- | :--- |
| `plugin/` | Catálogo distribuível: `plugin/plugin.json`, `plugin/rules/`, `plugin/skills/` (52), `plugin/agents/` (5) e `plugin/scripts/`. |
| `scripts/harness/` | Runtime `stdlib-only`: CLI, dispatcher de hooks (`hook.py`), guardas (`guards.py`), scanners, `catalog.py`, `verify.py`, `doctor.py`, `check_tamper.py`, `init.py` e `install_global.py`. |
| `harness/core.toml` | Baseline obrigatório com `required_gates` e `required_guards`, mesclado antes do `harness.toml` de cada projeto ([ADR-0011](docs/adr/0011-split-core-and-project-config.md)). |
| `harness/catalog.toml` | Manifesto declarativo de perfis (`1..3`), packs e skills (`core`, `profile`, `constellation`, `standalone`, `meta`), validado por `check_structure.py`. |
| `harness/baseline.json` | Hashes SHA-256 (LF) dos arquivos protegidos do kit para detecção de adulteração ([ADR-0014](docs/adr/0014-tamper-detection-baseline.md)). |
| `harness/templates/` | Sementes `project-owned` usadas pelo `init.py` (`CLAUDE.md`, `harness.toml`, `settings.claude.json`, `product.md`, `tech.md`, `structure.md`, `anti-patterns.md`, `links.txt`). |
| `harness/packs/` | 16 packs opt-in por stack: `python`, `node`, `web-ui`, `web-bff`, `research-guard`, `data-engineering`, `databricks`, `data-contracts`, `api-contracts`, `bi-pbip`, `terraform`, `azure-cloud`, `ai-engineering`, `github`, `release-craft` e `chatbot-agents`. |
| `harness.toml` | Configuração deste repositório: gates do grupo `harness` e escopo dos scanners locais. |
| `.claude/settings.json` | Hooks ativos protegendo o próprio `ai-harness` (`CWD = raiz`, comando ancorado em `${CLAUDE_PROJECT_DIR}`, [ADR-0033](docs/adr/0033-claude-hook-project-dir.md)). |
| `docs/` | ADRs (`docs/adr/`), [catálogo de perfis/packs/skills](docs/CATALOG.md), [guia de setup](docs/agent-setup.md), [princípios](docs/harness-principles.md) e [modelo de ameaças](docs/llm-threat-model.md). |
| `specs/` | Especificações `spec-driven`, uma pasta por feature (`requirements.md`, `design.md`, `tasks.md`, `progress.md`). |
| `tests/` | Suíte determinística (`tests/harness/`) e fixtures (`tests/fixtures/`), sem rede real, relógio real ou `sleep`. |

---

## Guia rápido de uso

### Onboarding em 1 Prompt (Agent-First)

Para configurar qualquer repositório com **1 prompt** ao agente (usando `--recommend`, `--profile`, `--packs` e `--skills`), siga o roteiro de [INSTALL_WITH_AGENT.md](INSTALL_WITH_AGENT.md) e consulte as opções completas em [docs/CATALOG.md](docs/CATALOG.md):

```powershell
# Inspecionar sinais do projeto e obter recomendação determinística
python scripts\harness\cli.py init --recommend --target <caminho-do-projeto> --json
```

### 1. Instalar o kit em um repositório (`ai-harness init` / `cli.py init`)

A partir de um clone deste repositório (ou via `uvx` apontando para o pacote empacotado `src/ai_harness/`), simule primeiro com `--dry-run` e depois aplique escolhendo o provedor (`--agent claude|claude|all|auto`), o perfil, os packs e as skills da stack:

```powershell
# Simular sem gravar arquivos (multi-provedor: claude, claude, all ou auto)
python scripts\harness\cli.py init --target <caminho-do-projeto> --agent all --profile 2 --packs python --dry-run

# Instalar via CLI empacotável (uvx) ou tools/install.py --agent
ai-harness init --target <caminho-do-projeto> --agent claude --profile 2 --packs python,web-bff --skills verify-app
python tools\install.py --agent claude --target <caminho-do-projeto> --profile 2 --packs python,web-bff --skills verify-app

# Atualizar arquivos kit-owned preservando o config existente (e migrando legado para .harness/config.toml)
python scripts\harness\cli.py init --target <caminho-do-projeto> --force
```

> [!NOTE]
> **Times mistos (`--agent all`):** pela política estrita de zero symlinks, as `4` regras `project-owned` (`product.md`, `tech.md`, `structure.md`, `anti-patterns.md`) são criadas tanto em `<alvo>/.claude/rules/` quanto em `<alvo>/.claude/rules/project/` e devem ser mantidas sincronizadas pelo time. Já o `CLAUDE.md` permanece como fonte única compartilhada (importado por `CLAUDE.md` via `@CLAUDE.md`) e o runtime fica em um único `<alvo>/.harness/`.

O plano inteiro é calculado e validado antes da primeira escrita: pedido inválido ou conflito não grava nada. No destino (`<alvo>`), tudo fica consolidado sob `<alvo>/.harness/`, `<alvo>/.claude/` e `CLAUDE.md` (sem pastas `scripts/` ou `harness/` na raiz), dividido em três grupos:

- **`kit-owned`** (atualizáveis com `--force`; conflito aborta sem `--force`): `<alvo>/.harness/runtime/`, `<alvo>/.harness/core.toml`, `<alvo>/.harness/baseline.json`, `<alvo>/.harness/catalog.toml`, Core Bundle em `<alvo>/.claude/{rules,agents,skills}/`, pastas dos packs em `<alvo>/.harness/packs/` e regras/skills/subagentes dos packs em `<alvo>/.claude/`.
- **mesclado:** `<alvo>/.claude/settings.json` recebe apenas as entradas do kit (incluindo hooks de packs como `research-guard` e `terraform`); entradas de terceiros são preservadas, e `--force` substitui somente as entradas do kit.
- **`project-owned`** (criados uma vez e nunca sobrescritos, nem com `--force`): `CLAUDE.md`, `<alvo>/.harness/config.toml` (migrado byte a byte de `harness.toml` legado se existir), `<alvo>/.claude/rules/{product,tech,structure,anti-patterns}.md`, `docs/adr/0000-template.md` (nos Perfis 2 e 3) e `<alvo>/docs/links.txt` (quando `research-guard` está selecionado). Sementes listadas em `[init] skip_templates` de `<alvo>/.harness/config.toml` são puladas.

Depois do `init`, rode no repositório alvo `python .harness/runtime/doctor.py` (ou `ai-harness doctor` com `cwd` no alvo; passar `--repo-root` ativa o modo externo da [ADR-0028](docs/adr/0028-openbot-phase2-external-mode-and-portability.md)) para conferir versão, Core Bundle e packs, e `python .harness/runtime/verify.py` para executar os gates.

### 2. (Opcional) Instalar o catálogo global em `~/.claude/`

O `init` não exige instalação global. Para ter o catálogo completo disponível em qualquer sessão, rode fora de uma sessão de agente (agentes não escrevem em `~/.claude/`):

```powershell
# Simular sem gravar arquivos em ~/.claude/
python scripts\harness\cli.py install-global --dry-run

# Instalar regras, skills, subagentes e scripts em ~/.claude/
python scripts\harness\cli.py install-global
```

Arquivos que já existem e diferem do `plugin/` são pulados; use `--force` para sobrescrevê-los.

### 3. Desenvolver e verificar dentro deste repositório

Pré-requisito: `uv` + Python `>= 3.11`.

```powershell
uv sync
```

| Objetivo | Comando |
| :--- | :--- |
| Gate rápido (entre tarefas) | `uv run python scripts/harness/verify.py --fast` |
| Gate completo (conclusão) | `uv run python scripts/harness/verify.py` |
| Apenas um grupo de gates | `uv run python scripts/harness/verify.py --group core` |
| Diagnóstico do ambiente | `uv run python scripts/harness/doctor.py` |
| Integridade SHA-256 dos controles | `uv run python scripts/harness/check_tamper.py` |
| Suíte de testes | `uv run pytest` |
| Lint e formatação | `uv run ruff check .` e `uv run ruff format --check .` |
| Checagem de tipos estrita | `uv run pyright` |
| Validação das specs | `uv run python scripts/harness/validate_spec.py --all` |
| Estrutura do harness e do `plugin/` | `uv run python scripts/harness/check_structure.py` |

`verify.py` executa os gates de `harness/core.toml` e `harness.toml` em ordem, para na primeira falha e imprime o gate, a saída relevante e a dica de correção. Gates com `requires_glob` sem arquivo correspondente aparecem como `SKIPPED`.

---

## Controles, guardas e packs

### Ciclo de hooks (`.claude/settings.json`)

- **`PreToolUse`:** roda as guardas. Bloqueio é fail-closed (código de saída `2` e motivo em `stderr`), inclusive para payload inválido ou guarda com erro. Guardas de confirmação devolvem `permissionDecision: "ask"`. Quando permitido, stdout vazio e saída `0` (nunca aprova automaticamente, preservando as confirmações do usuário).
- **`PostToolUse`:** limpa o journal transacional de integridade (`30s`) mantido por `cli.py` e termina com código `0` e stdout vazio.
- **`SessionStart`:** valida o baseline de controles e a integridade SHA-256 (`check_tamper.py`), injetando aviso em texto plano se houver divergência.
- **`Stop`:** respeita `stop_hook_active`, não roda nada com a árvore de trabalho limpa e, havendo mudanças, executa `verify --fast` até o teto de `2` continuações persistidas por conversa ([ADR-0013](docs/adr/0013-stop-hook-persisted-continuation-counter.md)), devolvendo `{"decision": "block", "reason": ...}` quando precisa de correção.

### Guardas em tempo real (`scripts/harness/guards.py`)

Todas obrigatórias via `required_guards` em `harness/core.toml`:

1. `secret_in_write` — bloqueia segredos e credenciais em escritas, edições parciais, prompts de subagentes e argumentos de ferramentas MCP.
2. `sensitive_file` — bloqueia leitura/busca em `.env*`, chaves privadas e credenciais locais (inclusive variantes como `.env.` e `.env::$DATA` no Windows).
3. `privileged_config` — protege `.claude/settings.json`, `harness/core.toml`, `harness/baseline.json`, configurações MCP e `~/.claude/` contra modificação por agentes.
4. `dangerous_shell` — bloqueia comandos destrutivos (`rm -rf`, `del /s /q`, `git push --force/--delete`, `git reset --hard`, `git clean -f`, `git branch -D`, `git config` de escrita, `--no-verify`, `iex`, `-EncodedCommand`, mutações via `python -c` em caminhos protegidos), atravessando wrappers como `env`, `pwsh -Command` e `Start-Process`.
5. `data_egress` — bloqueia envio de arquivos e dados para fora via `curl`, `wget`, `Invoke-WebRequest`/`Invoke-RestMethod`, `scp`/`rsync` e sockets.
6. `exfil_url` — bloqueia URLs remotas carregando blobs codificados em Markdown/HTML ou shell (exfiltração zero-click).
7. `subagent_routing` — exige modelo leve explícito (`sonnet` ou `haiku`) ao delegar para subagentes nativos do Claude Code (`general-purpose`, `Explore`, `Plan`); os subagentes do kit trazem o modelo no próprio frontmatter ([ADR-0019](docs/adr/0019-subagent-routing-guard.md), [ADR-0046](docs/adr/0046-session-audit-guard-hook-and-worktree-hardening.md)).
8. `git_workflow` — edições e `commit`/`push` só fora de `main`/`master`, no checkout principal ou em worktree ([ADR-0039](docs/adr/0039-optional-worktree.md), [ADR-0029](docs/adr/0029-git-worktree-commit-and-pr-approval.md), [ADR-0030](docs/adr/0030-git-guards-effective-cwd-and-no-verify.md), [ADR-0034](docs/adr/0034-git-history-subcommands-and-git-bash-paths.md)).
9. `harness_integrity` — impede quebra sintática, shadowing de subpacotes e escrita direta em `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)).
10. `pr_confirmation` — guarda de confirmação: abrir Pull Request (via `gh pr create` ou ferramentas MCP) exige aprovação humana explícita.

### Gates obrigatórios (`harness/core.toml`)

`secrets`, `untrusted`, `controls`, `code-risks`, `specs` e `structure`, todos `fast = true`. Neste repositório, o `harness.toml` acrescenta o grupo `harness`: `ruff-format`, `ruff-lint`, `pyright`, `pytest` e `test-determinism`.

### Packs opt-in (`harness/packs/`)

| Pack | Regras | Skills e subagentes | Gates / hooks |
| :--- | :--- | :--- | :--- |
| `python` | `python.md` | — | `py-format`, `py-lint` (`ruff`), `py-types` (`pyright`), `py-tests` (`pytest`), `py-audit`, `py-determinism`, `py-test-integrity` e `py-comments` (AST). |
| `node` | `node.md` | — | `node-lint`, `node-types`, `node-tests` e `node-audit` via scripts do `package.json`. |
| `web-ui` | `ui_ux_design.md` | `dtcg-design-tokens`, `dataviz-accessibility-darkmode`, `frontend-visual-craft` | Sem gates; WCAG 2.2 AA e Core Web Vitals. |
| `web-bff` | `web-bff.md` | `modular-monolith-bff`, `auth-bff-oauth` | Sem gates; fronteira BFF, OAuth/OIDC com cookies `__Host-`, CSRF e monólito modular. |
| `research-guard` | `research-policy.md` | — | Hook `PreToolUse` (`research_guard.py`) que restringe busca e leitura web a `docs/` e aos sites de `<alvo>/docs/links.txt`. |
| `data-engineering` | `data-engineering.md` | `medallion-lakeflow`, `spark-delta-optimization` | `spark-antipatterns` (AST PySpark/Delta/SQL em `.py`, `.ipynb`, `.sql`). |
| `databricks` | `databricks.md` | `dataops-ci-cd`, `medallion-lakeflow`, `spark-delta-optimization` | `dabs-sanity` (DABs, Serverless, segredos e FinOps Databricks). |
| `data-contracts` | `data-contracts.md` | `data-contracts-odcs`, `schema-drift-gatekeeper` | `data-contracts-sanity` (ODCS v3.x, referências em `<alvo>/contracts/` e digests `.sha256`). |
| `api-contracts` | `api-contracts.md` | `json-schema-cross-repo`, `openapi-contract-first`, `cross-repo-handoff` | `contract-hashes` (SHA-256 LF-normalizado de esquemas e `[ecosystem].contracts`). |
| `bi-pbip` | `bi-pbip.md` | `powerbi-pbip-tmdl`, `dataviz-accessibility-darkmode` | `pbip-sanity` (estrutura PBIR/`$schema`, lint DAX/BPA, indentação TMDL e PII em filtros JSON). |
| `terraform` | `terraform.md` | `terraform-iac` | `terraform-sanity` (análise estática `.tf`) e hook `PreToolUse` (`terraform_guard.py`) contra comandos mutantes e leitura de `.tfstate`/`.tfvars`. |
| `azure-cloud` | `azure-cloud.md` | `entra-fabric-oidc`, `azure-terraform-waf` | Sem gates; Azure (WAF/CAF), Terraform AVM, Entra ID e Microsoft Fabric com OIDC sem segredos estáticos. |
| `ai-engineering` | `ai-engineering.md` | `anthropic-claude-api`, `mcp-governance`, `secure-rag-design` | Sem gates; API Anthropic Claude, governança MCP e RAG seguro. |
| `github` | `github.md` | `pipeline-ci-cd` | `github-workflows-lint` (OIDC, SHA-40, `FINOPS-001`..`010` e `AGENT-CI-001`..`004`). |
| `release-craft` | `release-craft.md` | `conventional-commits-pr`, `changelog-patch-notes` | `changelog-sanity` (Keep a Changelog EN/PT-BR + SemVer em `CHANGELOG.md`). |
| `chatbot-agents` | `chatbot-agents.md` | `chatbot-context-memory`, `chatbot-agent-loop`, `chatbot-protocols-hitl`, `chatbot-evals-llmops`, `mcp-governance`, `secure-rag-design` | Sem gates; *context engineering*, loop durável, MCP/AG-UI, CaMeL e `pass^k`. |

---

## Fluxo de trabalho com o agente

O roteamento em tiers ([ADR-0015](docs/adr/0015-domain-packs-and-3-tier-routing.md)) usa as skills do Core Bundle:

- **Tier 0 (micro):** edição direta + `verify --fast` + inspeção do diff.
- **Tier 1 (`spec-fast-track`):** plano curto no chat, delegação ao `researcher`/`implementer` em modelo leve e `verify --fast`.
- **Tier 2 (`spec-driven`):** feature, contrato, arquitetura, segurança ou mais de 5 arquivos seguem `specs/<feature>/` (`Specify -> Design -> Tasks -> Implement`), gate completo e revisão por `code-reviewer` (+ `security-auditor` em superfície sensível).
- **Bugs (`fix-bug`):** começam por um teste de regressão que falha primeiro.
- **Git (`git-worktree-flow`):** toda edição em branch `feat|fix|chore/<slug>`, com worktree `../wt-<repo>-<slug>` opcional; abrir PR só com confirmação humana.

---

## Governança e documentos de referência

- **Raiz de recuperação ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)):** `scripts/harness/cli.py` é protegido contra edição por agentes; ajustes intencionais são feitos pelo humano fora da sessão, seguidos de `uv run python scripts/harness/check_tamper.py --update` e `uv run python scripts/harness/verify.py`.
- **Mudança de controle:** desativar ou enfraquecer hooks, guardas ou gates exige ADR em `docs/adr/` no mesmo conjunto de mudanças.
- **Contribuição e segurança:** [CONTRIBUTING.md](CONTRIBUTING.md) descreve o fluxo local e como estender packs; vulnerabilidades seguem o reporte privado de [SECURITY.md](SECURITY.md).
- **Documentação completa:** [CLAUDE.md](CLAUDE.md), [docs/agent-setup.md](docs/agent-setup.md), [docs/harness-principles.md](docs/harness-principles.md), [docs/llm-threat-model.md](docs/llm-threat-model.md) e as ADRs em `docs/adr/`.
