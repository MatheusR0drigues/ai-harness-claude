# ADR-0069: Code Gardening Neuro-Simbólico, Integridade de Testes e Governança FinOps de Agentes em CI

- Date: 2026-12-27
- Status: Accepted (complementa [ADR-0011](0011-split-core-and-project-config.md), [ADR-0014](0014-tamper-detection-baseline.md) e [ADR-0057](0057-github-pack-finops-rules.md))

## Context

Fluxos assistidos por agentes de código no `ai-harness` introduzem dois vetores de risco que os controles anteriores não cobriam em conjunto:

1. **Sabotagem ou erosão silenciosa de testes (*Test Tampering*):** supressões sem justificativa (`@pytest.mark.skip`, `@pytest.mark.skipif`, `@pytest.mark.xfail`, `# noqa`, `# type: ignore`), remoção de arquivos de teste, queda líquida de casos `def test_` / `async def test_` ou edição não autorizada de fixtures ouro (*Tests as Data*) para forçar passagem artificial em gates. O sensor `harness/packs/python/scripts/check_test_determinism.py` verifica apenas determinismo de execução (`datetime.now`, `time.time`, `time.sleep`, `psutil`) e deve permanecer intacto.
2. **Ausência de arquitetura normativa e guardas estáticas para Code Gardening e agentes autônomos em CI:** sem zonas de isolamento (*Safe Outputs*), protocolo *Reproduce-First*, promoção de regras recorrentes (*Ciclo Ratchet*) e travas rígidas de segurança/FinOps em workflows GitHub Actions, execuções agênticas podem gerar custos descontrolados (OWASP `LLM10`) ou operar com privilégios excessivos em `pull_request_target` (OWASP `LLM01` / `ASI02`).

Além disso, conforme a [ADR-0011](0011-split-core-and-project-config.md), sensores específicos de stack residem nos packs (`harness/packs/<pack>/scripts/`), mantendo `scripts/harness/` agnóstico de stack, e `scripts/harness/cli.py` permanece fora do alcance de edição por agentes.

## Decision

1. **Sensor ortogonal `stdlib-only` de integridade de testes (`harness/packs/python/scripts/check_test_integrity.py`):**
   - Implementar em Python `>= 3.11` com `0` dependências de terceiros (`stdlib-only`), operando `100%` offline (`US$ 0,00`), registrado como `py-test-integrity` em `harness/packs/python/pack.toml` e `test-integrity` em `harness.toml` com `fast = true` e `timeout = 120`, preservando `harness/packs/python/scripts/check_test_determinism.py` e `scripts/harness/cli.py` intocados.
   - **Camada estática (`ast` + `tokenize`):** detectar via AST `@pytest.mark.skip`, `@pytest.mark.skipif` e `@pytest.mark.xfail` (incluindo aliases) e via `tokenize.COMMENT` ocorrências de `# noqa` e `# type: ignore` (imunizando strings literais e docstrings) que não possuam justificativa textual explícita (`>= 10` caracteres descritivos na mesma linha, na linha imediatamente anterior ou no argumento `reason=` do decorador).
   - **Camada diferencial (`--base-ref`) e *Tests as Data* opt-in:** validar `--base-ref` contra `^[A-Za-z0-9_./~^-]+$` (recusando prefixo `-`) e invocar `git` apenas via `subprocess.run` com `argv` fixo (`shell=False`, `timeout=15`) para detectar remoção de arquivos de teste (`test-file-removed`) e redução líquida de funções `def test_` / `async def test_` (`test-count-regression`). Quando `[test_integrity].protected_fixtures` ou `--protected-fixtures` estiverem configurados (comportamento estritamente opt-in; vazio resulta em `0` violações), bloquear alterações não autorizadas nessas pastas (`tests-as-data-modified`). Exceções humanas legítimas exigem motivo explícito `>= 10` caracteres (`# test-integrity: allow-reduction - <motivo>`, `--allow-reduction-reason` ou `--allow-fixture-change-reason`) impresso em `stdout` (`AUDIT EXCEPTION`).
   - **Códigos de saída e formato:** `0` quando limpo, `1` em violação no formato `caminho:linha: [regra] detalhe`, e `2` sem editar arquivos em caminho inexistente, flag desconhecida, TOML malformado ou `--base-ref` inválido.

2. **Extensão `stdlib-only` em `harness/packs/github/scripts/check_github_workflows.py` (`AGENT-CI-001`..`AGENT-CI-004`):**
   - Preservar integralmente as `5` regras de segurança e `FINOPS-001`..`FINOPS-010` da [ADR-0057](0057-github-pack-finops-rules.md), mantendo `0` dependências externas (`0` PyYAML), severidade `error` e suporte integral a supressão auditável `# workflow-lint: allow <regra> - <motivo>` (motivo `>= 3` caracteres).
   - Detectar actions oficiais de agentes e CLIs (`claude`, `codex`, `aider`, `gemini`, `copilot`, `openhands`, `swe-agent`) exclusivamente em **posição de executável shell** (ignorando comentários, `echo`/`printf` e nomes de arquivos/pastas como `sync-claude.yml` ou `ai-harness-claude`) para evitar falsos positivos:
     - `AGENT-CI-001`: bloqueia `pull_request_target` + agente sem `environment:` ou guarda de autorização em `if:` (`author_association`, `github.actor`, `github.triggering_actor` ou `head.repo.full_name`).
     - `AGENT-CI-002`: bloqueia flags autônomas irrestritas (`--yolo`, `--dangerously-skip-permissions`, `--full-auto`, `--auto-approve`) e invocação headless `claude -p` / `claude --print` sem `--max-turns` e `--max-budget-usd` explícitos.
     - `AGENT-CI-003`: exige `timeout-minutes <= 15`, `--max-turns` (`>= 1`) e `--max-budget-usd` (`> 0`) simultaneamente em todo job `schedule` que invoque agente/CLI de IA.
     - `AGENT-CI-004`: exige verificação prévia de *Zero-Audit Skip* baseada em `git rev-list --count` em workflows `schedule` com agente/CLI de IA.

3. **Skill standalone `plugin/skills/code-gardening/` e catálogo mínimo:**
   - Criar `plugin/skills/code-gardening/SKILL.md` (`<= 200` linhas, front matter `name: code-gardening`) e `plugin/skills/code-gardening/references/ci-finops-and-ratchet.md`, mantendo `0` arquivos `.py` e `0` ocorrências de `LEAK_TERMS` (`{{` ou identificadores de outros IDEs).
   - Estruturar a skill em **5 zonas de confiança (*Safe Outputs*)** (Zona 0 simbólica offline a `US$ 0,00`; Zona 1 triagem read-only opt-in; Zona 2 reparo cirúrgico em branch isolada; Zona 3 validação + Draft PR; Zona 4 decisão e merge exclusivamente humanos), **4 fases incrementais** (`Fase 0` a `Fase 3`), protocolo **Reproduce-First** (evidência determinística prévia antes de editar código) e **Ciclo Ratchet** (todo padrão corrigido manualmente em `>= 2` revisões distintas é promovido a sensor determinístico `stdlib-only` a `US$ 0,00` e tem sua prosa redundante removida da skill/regras).
   - Registrar `[skills.code-gardening]` em `harness/catalog.toml` com `regime = "standalone"`, `min_profile = 2`, `composes_with` incluindo `write-tests`, `fix-bug`, `review` e `pipeline-ci-cd`, e sem `detect_hints` amplos para evitar recomendações espúrias.

4. **Travas obrigatórias de Governança de Custo / FinOps (Requisito 5):**
   - **Opt-in estrito:** sensores locais operam `100%` offline a `US$ 0,00`; nenhum workflow agendado com LLM é ativado por padrão sem configuração humana explícita.
   - ***Zero-Audit Skip* (7 dias):** toda rotina agendada executa primeiro `git rev-list --count` sobre os últimos `7` dias e encerra com `0` chamadas a LLM (`US$ 0,00`) se a contagem for `0`.
   - **Tetos por execução:** `timeout-minutes <= 15`, `--max-turns >= 1` e `--max-budget-usd > 0` obrigatórios em cada job de agente agendado ou headless.
   - **Disjuntor de fila (*Maintenance-Only Mode*) e limites de entrega:** máximo de `5` Draft PRs abertos simultaneamente (abortando novas chamadas ao LLM ao atingir `5`), máximo de `1` issue semanal de diagnóstico, escopo máximo de `4` arquivos e `< 100` linhas por PR, `0` operações de *auto-merge* e proibição absoluta de alterar `.github/`, `AGENTS.md`, `harness/core.toml`, `.harness/` e `tests/**` durante reparos autônomos.

5. **Governança de `harness/baseline.json` (`ADR-0014`):**
   - Como a inclusão de `[test_integrity]` (`include`, `exempt_paths`, `protected_fixtures`) em `scripts/harness/config.py` modifica arquivo monitorado por `scripts/harness/check_tamper.py`, a atualização de `harness/baseline.json` via `scripts/harness/check_tamper.py --update` é executada exclusivamente pelo mantenedor humano em tarefa dedicada (`- _Executor: humano_` / `WAITING_HUMAN`), em conformidade com a [ADR-0014](0014-tamper-detection-baseline.md) e sem alterar `.agents/hooks.json` ou `harness/core.toml`.

## Consequences

- Repositórios com o pack `python` ganham proteção determinística rápida (`fast = true`, `US$ 0,00`) contra sabotagem de testes e alteração não autorizada de fixtures *Tests as Data*, mantendo `check_test_determinism.py` desacoplado e intacto.
- Workflows GitHub Actions com agentes autônomos passam a ser auditados offline antes do merge contra riscos de `pull_request_target`, flags irrestritas e execução agendada sem tetos de custo ou *Zero-Audit Skip*.
- Projetos que adotam Code Gardening mantêm gasto `US$ 0,00` por padrão e convertem defeitos recorrentes (`>= 2` revisões) em sensores estáticos baratos via *Ciclo Ratchet*, reduzindo inflação de contexto.
- A edição de `scripts/harness/config.py` requer pausa explícita para refresh humano de `harness/baseline.json`, preservando a cadeia de confiança contra adulteração de controles.
