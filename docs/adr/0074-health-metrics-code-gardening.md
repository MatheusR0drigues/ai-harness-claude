# ADR-0074: Coletor Determinístico `health_metrics.py` (`stdlib-only`) e Contrato JSON `v1.0` para Code Gardening

- Data: 2026-12-28
- Status: Aceito (complementa [ADR-0009](0009-self-recovery-root-and-cli-boundary.md), [ADR-0011](0011-split-core-and-project-config.md), [ADR-0014](0014-tamper-detection-baseline.md), `ADR-0066`, [ADR-0069](0069-code-gardening-and-test-integrity.md) e [ADR-0072](0072-audit-deps-waivers.md))

## Contexto

Com a introdução da skill `code-gardening` e do sensor `check_test_integrity.py` ([ADR-0069](0069-code-gardening-and-test-integrity.md)) e dos waivers temporários declarativos `[[audit.exceptions]]` ([ADR-0072](0072-audit-deps-waivers.md)), o `ai-harness` passou a oferecer guardrails determinísticos contra sabotagem de testes e exceções permanentes de vulnerabilidades. Contudo, faltava uma peça central de medição quantitativa, offline (`US$ 0,00`) e reproduzível para orientar ciclos de Code Gardening (Zona 0 e Fases 0–1):

1. **Visibilidade consolidada do estoque de dívida técnica:** contar em valores absolutos (nunca mascarados apenas por densidade) waivers ativos/expirando/vencidos, supressões estáticas em Python e JS/TS (`# noqa`, `# type: ignore`, `@pytest.mark.skip`/`skipif`/`xfail`, `eslint-disable*`, `@ts-expect-error`, `@ts-ignore`) e exceções de fronteira arquitetural.
2. **Priorização objetiva por churn em produção:** cruzar frequência de commits, volume de linhas alteradas, LOC e supressões exclusivamente em código de produção na janela recente (`window_days`), separando sinal principal de sinais auxiliares secundários (como arquivos `> 500` LOC).
3. **Orçamento de jardinagem e ratchet `shrink-only`:** verificar se commits de jardinagem respeitam os limites da Zona 2 (`<= 4` arquivos e `<= 100` linhas) e oferecer linha de base opt-in (`[gardening.baseline]`) capaz de bloquear regressões (`--check-baseline`) e waivers vencidos (`--fail-on-expired-waiver`).
4. **Segurança contra injeção de prompt indireta (`OWASP LLM01`) e execução arbitrária (`LLM05`/`ASI02`):** o payload JSON pode ser consumido tanto por pipelines CI quanto por agentes de código, exigindo `0` texto livre em `stdout` e proibição estrita de comandos arbitrários declarados em TOML.
5. **Neutralidade de orquestrador e invariantes estruturais:** o runtime deve permanecer `100%` `stdlib-only`, agnóstico de orquestrador (Google Antigravity, CLI local e GitHub Actions, conforme `ADR-0066`), sem criar novo pack, sem editar `scripts/harness/cli.py` ([ADR-0009](0009-self-recovery-root-and-cli-boundary.md)) e sem adicionar gate obrigatório em `harness/core.toml` ([ADR-0011](0011-split-core-and-project-config.md)).

## Decisão

1. **Runtime central `scripts/harness/health_metrics.py` projetado automaticamente em `.harness/runtime/health_metrics.py`:**
   - Criar `scripts/harness/health_metrics.py` em Python `>= 3.11`, `stdlib-only`, estritamente somente leitura (`0` mutações em disco) e `100%` offline (`US$ 0,00`).
   - Aproveitar a projeção automática existente em `scripts/harness/init.py` (`kit_files()` projeta todo `scripts/harness/*.py` exceto `init.py` e `catalog.py`), sem editar `scripts/harness/cli.py`, sem alterar `harness/core.toml` e sem criar novo pack.
   - Reutilizar diretamente `scripts/harness/config.py` (`resolve_config_path` e `parse`) para respeitar a precedência `.harness/config.toml > harness.toml`, validar `[gardening]` e reaproveitar integralmente `[[audit.exceptions]]` da [ADR-0072](0072-audit-deps-waivers.md), com modo zero-config quando nenhum arquivo de configuração estiver presente.

2. **Seção opt-in `[gardening]` e subtabela `[gardening.baseline]` em `scripts/harness/config.py`:**
   - Adicionar `"gardening"` em `TOP_LEVEL_KEYS` com validação estrita e `100%` opcional:
     - `prod_include` / `prod_exclude` (globs POSIX relativos seguros, com `prod_exclude` somado a `DEFAULT_PROD_EXCLUDE` para nunca expor testes, docs, specs, lockfiles, `dist/`, `build/`, `.harness/` ou `.agents/` como código de produção).
     - `window_days` (`7..90`, padrão `30`), `zero_audit_days` (`1..30`, padrão `7`), `top_hotspots` (`1..50`, padrão `15`), `gardening_branch_prefixes` (lista não vazia de prefixos seguros, padrão `["gardening/"]`), `max_files_per_commit` (`>= 1`, padrão `4`) e `max_lines_per_commit` (`>= 1`, padrão `100`).
     - Subtabela opcional `[gardening.baseline]` (`shrink-only`): `max_waivers`, `max_suppressions`, `max_boundary_exceptions` (inteiros `>= 0`, rejeitando booleanos).
   - Proibir qualquer comando executável declarado em `[gardening]`: na v1 o coletor executa somente `git` com `argv` fixo (`shell=False`, `timeout=15`), leitura passiva do filesystem e validação estrita de arquivos JSON locais passados por `--sensor-report <path>` no schema fechado `{"source": "<safe-id>", "by_rule": {"<RULE_ID>": int}, "exceptions": int}`.

3. **Contrato JSON `v1.0` congelado e invariante `LLM01`-safe (`0` texto livre em `stdout`):**
   - Emitir exatamente os `9` campos raiz: `schema_version` (`"1.0"`), `generated_at_utc`, `repo`, `activity`, `debt_stock` (`waivers`, `suppressions` via `tokenize.COMMENT` + `ast` em Python e lexer de comentários imune a strings/template literals em JS/TS, e `boundary_exceptions`), `churn_hotspots`, `structural_health` (`large_files_reference` com `threshold_loc = 500` explicitamente sinal auxiliar secundário + `sensor_violations`), `gardening_activity` e `baseline_check`.
   - Bloquear integralmente a emissão de `reason`/`adr` de waivers, textos após diretivas de supressão, mensagens livres de commit, trechos de código-fonte ou `stderr` bruto do `git` em `stdout`.
   - Congelar os códigos de saída: `0` = coleta ok (incluindo curto-circuito `--zero-audit-skip` com `0` commits em `< 100 ms`); `1` = regressão `shrink-only` com `--check-baseline` ou waiver vencido com `--fail-on-expired-waiver`; `2` = falha *fail-closed* (CLI, TOML, Git ou `--sensor-report` inválido, `stdout` vazio e `0` edições).

4. **Documentação na skill `code-gardening`, compatibilidade Claude Code e bump SemVer MINOR `0.25.0`:**
   - Atualizar `plugin/skills/code-gardening/SKILL.md` (`<= 200` linhas, `0` `.py`, `0` `LEAK_TERMS`, `0` menção a orquestradores externos) e `plugin/skills/code-gardening/references/ci-finops-and-ratchet.md`, além do bloco comentado `[gardening]` em `harness/templates/harness.toml`.
   - Garantir exportação limpa em `tools/export_claude.py` e sincronizar o bump SemVer MINOR `0.24.1 -> 0.25.0` em `CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `plugin/plugin.json`, `scripts/harness/doctor.py`, `README.md`, `tools/_claude_templates.py` e suíte de testes.

5. **Justificativa formal ([ADR-0014](0014-tamper-detection-baseline.md)) para alteração de arquivos protegidos por `harness/baseline.json`:**
   - **`scripts/harness/health_metrics.py` (novo):** coletor `stdlib-only` adicionado ao runtime monitorado automaticamente por `check_tamper.py` (`rglob("*.py")`).
   - **`scripts/harness/config.py` (atualizado):** inclusão da chave opt-in `"gardening"`, `GardeningBaseline`, `GardeningSettings` e `_parse_gardening`.
   - **`scripts/harness/doctor.py` (atualizado):** incremento SemVer de `KIT_VERSION = "0.25.0"` para paridade de versão.
   - Conforme a [ADR-0014](0014-tamper-detection-baseline.md) e o controle `OWASP ASI03`, nenhum agente edita `harness/baseline.json`, `scripts/harness/cli.py`, `harness/core.toml` ou `.agents/hooks.json`: o refresh dos hashes via `uv run python scripts/harness/check_tamper.py --update` ocorre em etapa dedicada `- _Executor: humano_` (`WAITING_HUMAN`) antes do gate final `verify.py`.

## Alternativas Consideradas

- **Permitir comandos customizados em `[gardening]` para rodar linters e checadores de boundary:** descartada por violar `LLM05` e `ASI02` (execução arbitrária guiada por arquivo de configuração) e por quebrar a garantia `stdlib-only` / offline determinística.
- **Incluir `health_metrics.py` como gate obrigatório em `harness/core.toml`:** descartada para preservar `100%` de retrocompatibilidade e natureza opt-in nos repositórios consumidores.
- **Criar um novo pack em `harness/packs/`:** descartada porque o coletor é transversal/agnóstico de stack e já reutiliza `scripts/harness/config.py` diretamente no runtime central.
- **Reportar apenas densidade de supressões (por KLOC) ou incluir `reason` / mensagens de commit no JSON:** descartada porque densidade mascara crescimento absoluto de dívida técnica e texto livre em `stdout` abre superfície direta de injeção de prompt (`LLM01`).
- **Usar numeração `ADR-0073`:** descartada porque `0073` está reservado para outra entrega paralela no repositório.

## Consequências

- **Segurança (`OWASP LLM01 / LLM02 / LLM05 / LLM10`, `ASI01 / ASI02 / ASI03`):**
  - `stdout` torna-se consumível com segurança por agentes e pipelines de CI sem exposição de texto livre (`LLM01`), sem vazamento de código/segredos (`LLM02`), sem execução arbitrária (`LLM05`/`ASI02`), com timeouts e curto-circuito `--zero-audit-skip` (`LLM10`) e preservação integral da tamper baseline sob controle humano (`ASI03`).
- **Operação e Manutenção:**
  - Qualquer consumidor atualizado via `cli.py init --force` recebe `.harness/runtime/health_metrics.py` automaticamente, pronto para uso local, em Google Antigravity, no espelho Claude Code ou em GitHub Actions a custo `US$ 0,00`.
  - Evoluções futuras do contrato JSON exigirão incremento de `schema_version` (`1.x` aditivo ou `2.0` breaking) e manutenção da invariante `LLM01`-safe validada por testes determinísticos.
