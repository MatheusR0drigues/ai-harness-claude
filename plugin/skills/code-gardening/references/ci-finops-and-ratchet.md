# Referência: Zonas Safe Outputs, Governança FinOps e Ciclo Ratchet

Detalhamento operacional complementar da skill `code-gardening` para uso em projetos perfil `>= 2`.

## 1. Matriz Detalhada das 5 Zonas de Confiança (*Safe Outputs*)

| Zona | Escopo | Entrada | Saída Permitida | Travas e Custo |
| :--- | :--- | :--- | :--- | :--- |
| **Zona 0** | Sensores `stdlib-only` e `.harness/runtime/health_metrics.py` | Árvore de código e relatórios `--sensor-report` | Código de saída `0`/`1`/`2`, diagnósticos e JSON `v1.0` `LLM01`-safe | `100%` offline, `US$ 0,00`, zero LLM |
| **Zona 1** | Triagem agendada opt-in | Diff dos últimos `7` dias e coleta `--format json` | Até `1` issue semanal de diagnóstico | Exige *Zero-Audit Skip* (`git rev-list --count` / `--zero-audit-skip`) |
| **Zona 2** | Branch isolada de reparo | Falha reproduzida (*Reproduce-First*) | Patch mínimo no código-fonte | `<= 4` arquivos, `< 100` linhas, proibido em superfícies críticas |
| **Zona 3** | Validação e proposta | Branch com sensores verdes | Draft PR (nunca pronto para merge) | Disjuntor *Maintenance-Only Mode* (`<= 5` Draft PRs abertos) |
| **Zona 4** | Aprovação e integração | Draft PR auditado | Revisão e merge humano | `0` *auto-merge*, revisão independente obrigatória |

### Superfícies Absolutamente Proibidas para Reparos Autônomos

Durante qualquer reparo autônomo em **Zona 2**, o agente está proibido de modificar:
- `.github/` (workflows, actions e configurações de CI/CD)
- `CLAUDE.md` (contratos operacionais do repositório)
- `harness/core.toml` (baseline obrigatória de controles)
- `.harness/` (runtime, configurações e baseline do kit instalado)
- `tests/**` (suítes de teste e fixtures protegidas *Tests as Data*, salvo pedido humano explícito com reprodução prévia auditada)

## 2. Exemplo Opt-In em CI: *Zero-Audit Skip* + *Maintenance-Only Mode*

Nenhum workflow com LLM deve vir ativado por padrão. Quando a pessoa mantenedora optar por habilitar em CI (Fases `2` ou `3`), o job deve respeitar `timeout-minutes <= 15`, *Zero-Audit Skip* (`7` dias), disjuntor de `5` Draft PRs, `--max-turns` e `--max-budget-usd`:

```yaml
jobs:
  code-gardening-precheck:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    outputs:
      commits: "$COMMITS"
      open_drafts: "$DRAFTS"
    steps:
      - uses: actions/checkout@08c6903cd8c0fde910a37f88322edcfb5dd907a8
        with:
          fetch-depth: 0
          persist-credentials: false
      - id: changes
        run: |
          COMMITS=$(git rev-list --count --since="7 days ago" HEAD)
          echo "commits=$COMMITS" >> "$GITHUB_OUTPUT"
      - id: queue
        run: |
          # Consulta somente leitura da fila de Draft PRs de Code Gardening;
          # se >= 5 Draft PRs abertos, entra em Maintenance-Only Mode (0 chamadas LLM).
          echo "open_drafts=0" >> "$GITHUB_OUTPUT"

  code-gardening-agent:
    needs: code-gardening-precheck
    if: needs.code-gardening-precheck.outputs.commits != '0' && fromJSON(needs.code-gardening-precheck.outputs.open_drafts) < 5
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    permissions:
      contents: write
      pull-requests: write
    steps:
      - run: |
          claude -p "Execute triagem ou reparo Reproduce-First respeitando <= 4 arquivos e < 100 linhas." \
            --max-turns 8 \
            --max-budget-usd 0.50
```

> Nota: na configuração real do workflow opt-in, utilize as variáveis de saída do job `needs` conforme a sintaxe do runner sem expor tokens em logs e mantendo `0` *auto-merge*.

## 3. Checklist de Promoção do Ciclo Ratchet

Quando o mesmo tipo de falha ou achado for corrigido manualmente em `>= 2` revisões distintas:

- [ ] **Evidência de recorrência:** registrar ao menos `2` ocorrências concretas em revisões ou PRs separados.
- [ ] **Especificação determinística:** definir regra fechada (`[regra]`), critério de falso positivo zero e mensagem `caminho:linha: [regra] detalhe`.
- [ ] **Implementação `stdlib-only`:** implementar o sensor em Python `>= 3.11` usando apenas biblioteca padrão (`US$ 0,00`, offline, timeout `<= 120 s`).
- [ ] **Cobertura de testes:** adicionar casos positivos, negativos e de borda com `tmp_path` e sem rede, relógio real ou `sleep`.
- [ ] **Poda de contexto:** remover a instrução em prosa equivalente da skill ou regra assim que o sensor estiver ativo nos gates (`verify --fast`).

## 4. Coletor `.harness/runtime/health_metrics.py` e Contrato JSON `v1.0`

O coletor roda em **Zona 0 / Fases 0–1** de forma estritamente somente leitura, `stdlib-only` e `100%` offline (`US$ 0,00`), sem acionar LLM nem depender de orquestradores específicos.

### Flags Suportadas e Códigos de Saída

| Flag | Efeito | Código de Saída |
| :--- | :--- | :--- |
| `--format json` | Emite o documento JSON `v1.0` em `stdout`. | `0` quando saudável |
| `--zero-audit-skip` | Se `git rev-list --count` na janela `zero_audit_days` for `0`, emite JSON `v1.0` mínimo sem varrer arquivos. | `0` imediato |
| `--check-baseline` | Avalia tetos *shrink-only* de `[gardening.baseline]` (`max_waivers`, `max_suppressions`, `max_boundary_exceptions`). | `1` se houver regressão |
| `--fail-on-expired-waiver` | Bloqueia quando existir waiver expirado (ignorado se `--zero-audit-skip` disparar). | `1` se expirado `>= 1` |
| `--sensor-report <path>` | Ingere arquivo JSON fechado (`source`, `by_rule`, `exceptions`), repetível (`<= 1 MiB`). | `2` em schema inválido |

Erros de CLI, repositório Git sem `HEAD`, `.harness/config.toml` inválido ou relatório malformado encerram em modo *fail-closed* com código `2` e `stdout` vazio.

### Invariante `LLM01`-Safe (Zero Texto Livre)

O contrato JSON **`v1.0`** contém exatamente `9` campos raiz (`schema_version`, `generated_at_utc`, `repo`, `activity`, `debt_stock`, `churn_hotspots`, `structural_health`, `gardening_activity`, `baseline_check`). Para impedir injeção de prompt indireta (`LLM01`), o coletor emite **zero texto livre**: apenas números, booleanos, datas ISO, enums fechados, SHAs de commit, identificadores validados por allowlist e caminhos POSIX relativos (sem `reason`/`adr` de waivers, sem comentários após supressões, sem mensagens livres de commit e sem `stderr` bruto).

### Configuração Opt-In em `.harness/config.toml`

```toml
[gardening]
prod_include = []
prod_exclude = []
window_days = 30                      # 7..90
zero_audit_days = 7                   # 1..30
top_hotspots = 15                     # 1..50
gardening_branch_prefixes = ["gardening/"]
max_files_per_commit = 4              # >= 1 (Zona 2)
max_lines_per_commit = 100            # >= 1 (Zona 2)

[gardening.baseline]
max_waivers = 0                       # >= 0 (shrink-only)
max_suppressions = 0                  # >= 0 (shrink-only)
max_boundary_exceptions = 0           # >= 0 (shrink-only)
```
