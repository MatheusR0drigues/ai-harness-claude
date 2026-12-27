# Referência: Zonas Safe Outputs, Governança FinOps e Ciclo Ratchet

Detalhamento operacional complementar da skill `code-gardening` para uso em projetos perfil `>= 2`.

## 1. Matriz Detalhada das 5 Zonas de Confiança (*Safe Outputs*)

| Zona | Escopo | Entrada | Saída Permitida | Travas e Custo |
| :--- | :--- | :--- | :--- | :--- |
| **Zona 0** | Sensores `stdlib-only` locais e em CI | Árvore de código e workflows | Código de saída `0`/`1`/`2` e diagnósticos | `100%` offline, `US$ 0,00`, zero LLM |
| **Zona 1** | Triagem agendada opt-in | Diff dos últimos `7` dias | Até `1` issue semanal de diagnóstico | Exige *Zero-Audit Skip* (`git rev-list --count`) |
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
