# Orquestração por Plataforma e Contrato de Paralelismo

Define como coordenar múltiplos repositórios em worktrees dedicadas mantendo **no máximo `1` executor ativo por repositório** e **serialização *single-writer* em *hotspots***.

## 1. Invariantes Universais de Execução

- **Isolamento por worktree:** cada lote ativo (`code` ou `iac`) de um repositório executa em sua própria worktree dedicada (`../wt-<repo-slug>-<batch-slug>-code` ou `-iac`).
- **Um executor por repositório (`max_executors_per_repo = 1`):** nunca dispare dois executores concorrentes no mesmo repositório; se houver múltiplas candidatas no mesmo repositório, execute sequencialmente na ordem emitida por `../../scripts/ecosystem_ops.py batch-plan`.
- **Hotspots serializados:** qualquer arquivo listado em `hotspots[]` deve concluir a tarefa no Lote 1 (`code`) antes de iniciar a tarefa que o referencia no Lote 2 (`iac`) ou na candidata seguinte.

## 2. Modo A — Sessões Isoladas (1 Sessão por Repositório)

Recomendado para entregas com contratos cross-repo (`cross-repo-handoff`) e preservação estrita de *Prefix Caching*:

1. **Sincronização de estado (`spec_sync.py`):** coordene produtor e consumidores com `python ../../scripts/spec_sync.py init|update|dispatch|watch|parity|record-pr --transport claude`.
2. **Hooks locais ativos:** confirme que `.claude/settings.json` está ativo em cada worktree protegendo pré-escrita de segredos, edição em branch protegida e trava de confirmação de PR.
3. **Abertura coordenada de PRs:** cada sessão abre apenas o PR do próprio repositório após passar `verify.py`, revisão independente e aprovação humana explícita pela trava `pr_confirmation`.

## 3. Modo B — Subagentes Paralelos Multi-Worktree (`.claude/agents/`)

Recomendado quando o coordenador despacha lotes independentes em múltiplos repositórios sem acoplamento de contrato em tempo real:

1. **Despacho via `.claude/agents/`:** o coordenador lê o plano JSON de `batch-plan`, agrupa por onda topológica sem violar `cross_repo_deps` e aciona subagentes paralelos (`implementer`/`researcher` de `.claude/agents/`) respeitando no máximo `1` executor por repositório em worktree dedicada com `.claude/settings.json` ativo.
2. **Consolidação de evidências:** cada subagente reporta apenas `arquivo:linha`, saída real de `verify.py` e `git diff --stat`, sem despejar arquivos inteiros no contexto do coordenador.
3. **Limitação de escopo:** subagentes nunca abrem PR nem aplicam `terraform apply` autonomamente; todas as mutações externas aguardam o Gate Humano 2 no coordenador.

## 4. Revisão Independente e Trava de Aprovação de PR

- **Contexto novo obrigatório:** quem implementou o código ou a configuração IaC nunca aprova a própria mudança. Acione `code-reviewer` e `security-auditor` em contexto limpo após `verify.py` retornar código `0`.
- **Trava explícita de PR (`pr_confirmation`):** nenhum PR é aberto sem confirmação explícita do humano no Gate Humano 2 listando repositório, branch, resumo de impacto e saídas dos gates.
