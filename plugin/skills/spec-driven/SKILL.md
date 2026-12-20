---
name: spec-driven
description: "Conduz feature ou mudança não trivial pelas fases Specify, Design, Tasks e Implement em specs/<feature>/, com gate determinístico e aprovação explícita do usuário entre as fases, usando os subagentes planner, implementer e code-reviewer. Use ao iniciar ou retomar uma feature, mudança de contrato ou arquitetura, refatoração ampla ou quando pedirem uma spec."
---

# Fluxo Spec-Driven (Tier 2)

Quatro fases em ordem: `Specify -> Design -> Tasks -> Implement`. Nunca inicie uma fase sem que o gate da anterior passe **e** sem aprovação explícita do usuário sobre o resultado da fase. Nunca pule um gate nem edite o validador para ele passar: corrija o documento.

**Triagem de Tier (economia de tokens):**
- **Tier 0 (Micro):** typo, texto ou flag isolada (1–2 arquivos) -> direto com `verify --fast` e inspeção do diff.
- **Tier 1 (Fast-Track):** tarefa focalizada até 3–5 arquivos sem novo contrato externo, dependência ou risco de segurança -> use `../spec-fast-track/SKILL.md` inline no chat, sem criar arquivos em `specs/`.
- **Tier 2 (este fluxo):** feature nova, quebra/criação de contrato ou schema, arquitetura, `>5` arquivos, dependência nova ou superfície sensível (auth, rede, PII, segredos, harness).

## Papéis e Roteamento de Modelos

| Papel | Quem | Modelo | Faz |
| :--- | :--- | :--- | :--- |
| Pesquisa | subagente `researcher` | `haiku` | mapeia arquivos, contratos e riscos (somente leitura) |
| Planejamento | subagente `planner` | `inherit` | redige requirements, design e tasks e devolve o conteúdo ao coordenador |
| Implementação | subagente `implementer` | `sonnet` (escala para `inherit` após 1ª falha) | executa uma tarefa por vez, com testes primeiro |
| Avaliação | subagente `code-reviewer` (+ `security-auditor` se sensível) | `inherit` | revisão independente com `VEREDITO: PASS` ou `VEREDITO: FAIL` |

Você atua como coordenador: delega aos subagentes passando sempre o **caminho absoluto da worktree/workspace** (para uso obrigatório em `Read`/`Edit`/`Write`), grava os documentos, executa os gates e pede aprovação ao usuário. Os subagentes devolvem seus relatórios diretamente ao coordenador (usando apenas o `conversationId` UUID exato do coordenador, nunca `"parent"` nem UUID inventado; ou devolvendo o relatório completo na saída final do turno quando o runtime já entrega automaticamente ao pai). Sem suporte a subagentes, execute os papéis em sequência lendo o arquivo de cada um como instrução de papel e releia o diff do zero na avaliação (regra `behavior.md`, seção 8).

- **Independência na revisão:** Sessões no mesmo contexto **não substituem** a revisão independente em contexto novo via `code-reviewer` (mais `security-auditor` em superfícies sensíveis) no Tier 2.
- **Teto de concorrência:** limite a concorrência a no máximo `3` subagentes somente leitura simultâneos (`researcher` ou `Explore`) para perguntas disjuntas. Na fase `Implement`, use estritamente `1` subagente `implementer` por vez (1 tarefa por vez em ordem sequencial). Proibido paralelismo em lote mecânico.

## Validador de Specs

- Com o kit local no repositório: `python scripts/harness/validate_spec.py specs/<feature>`.
- Sem o kit local: utilitário do plugin `../../scripts/validate_spec.py` (caminho relativo a este `SKILL.md`; resolva para caminho absoluto antes de executar), por exemplo `python <pasta-desta-skill>/../../scripts/validate_spec.py specs/<feature>`.
- Resultado esperado: `SPEC VALID`. Qualquer outra saída reprova o gate.

## 0. Preparação

1. Se o `Plan Mode` nativo estiver ativo, feche o plano via `exit_plan_mode` antes de gravar `specs/<feature>/`.
2. Escolha um nome kebab-case para a feature (por exemplo `exportar-relatorio`).
3. Crie `specs/<feature>/` na raiz do repositório.
4. Copie os modelos de `resources/` desta skill: `requirements.md`, `design.md`, `tasks.md` e `progress.md`. Para bug em caminho crítico, use também `bugfix.md` (skill `fix-bug`).
5. Delegue ao `researcher` o mapeamento de arquivos, contratos e riscos, em paralelo ao `planner` quando as perguntas forem independentes.

## 1. Specify -> `requirements.md`

- Cada requisito tem `### Requisito <n>: <título>`, a linha `**História:** Como <papel>, quero <capacidade>, para <benefício>.` e `#### Critérios de Aceite` com critérios EARS numerados:
  - `QUANDO <gatilho>, o sistema DEVE <resposta>.`
  - `SE <condição indesejada>, ENTÃO o sistema DEVE <tratamento>.`
  - `ENQUANTO <estado>, o sistema DEVE <comportamento>.`
  - `ONDE <recurso opcional ativo>, o sistema DEVE <comportamento>.`
  - `O sistema DEVE <comportamento ubíquo>.`
- Cada critério é observável e testável: números, limites de tempo, códigos de retorno, mensagens exatas.
- Termos vagos reprovam o gate: rápido, adequado, fácil, amigável, intuitivo, eficiente, robusto, escalável, otimizado.
- Seção `## Fora de Escopo` obrigatória.
- Pergunte sobre qualquer ambiguidade; nunca invente escopo.
- **Gate 1:** validador imprime `SPEC VALID` e o usuário aprova explicitamente os requisitos.

## 2. Design -> `design.md`

- Arquitetura (mermaid quando ajudar), componentes e contratos públicos, modelo de dados e tratamento de erros.
- Tabela de decisões (`D1`, `D2`, ...) com data, motivo e alternativa descartada. Apresente alternativas com prós e contras e deixe o usuário escolher.
- Seção `## Segurança` obrigatória: modelo de ameaças OWASP LLM/ASI/MCP desta mudança, uma linha por ameaça (ameaça -> controle -> gate ou teste que verifica), mais as ameaças consideradas e não cobertas, com motivo. O checklist é a regra `ai-security.md`.
- Estratégia de testes mapeando cada critério de aceite a um teste planejado.
- **Gate 2:** validador imprime `SPEC VALID` (ele confere `## Segurança`) e o usuário aprova explicitamente o design.

## 3. Tasks -> `tasks.md`

- Fatias verticais pequenas; a tarefa de teste vem antes da implementação; cada tarefa tem demo ou comando de verificação.
- `_Requisitos: 1.1, 1.2_` cita IDs de critérios existentes; `_Depende de: 1.1_` cita só tarefas anteriores (sem dependência para frente e sem ciclos).
- Tarefas opcionais são marcadas `- [ ]* <id>`; tarefa obrigatória nunca depende de opcional.
- **Gate 3:** validador imprime `SPEC VALID` e o usuário aprova explicitamente o plano.

## 4. Implement

- Delegue ao `implementer` com `model: sonnet` uma tarefa por vez, em ordem, com as dependências concluídas e o caminho absoluto da worktree. O par TDD **Red -> Green** de cada tarefa (escreve o teste -> vê falhar -> implementa -> roda `verify --fast` verde) ocorre inteiro dentro do mesmo turno do `implementer` antes de encerrar.
- Se `verify --fast` falhar 1 vez no modelo leve, escale a 2ª tentativa para `model: inherit` levando o erro do sensor; na 2ª falha consecutiva da mesma abordagem, pare pelo ciclo anti-loop, registre em `progress.md` e mude a estratégia ou pergunte ao usuário.
- Entre tarefas: `python scripts/harness/verify.py --fast` verde antes de seguir (sem kit local, os testes e lint rápidos do projeto).
- Ao fim de cada tarefa, marque-a como `[x]` em `tasks.md`, atualize o bloco ativo de `progress.md` (paginação: mantenha o estado atual enxuto no topo) e faça `git commit` na branch de feature após `verify --fast` verde.
- Após a última tarefa: `python scripts/harness/verify.py` completo, `git diff --stat` relido e skill `review` com o `code-reviewer` em contexto novo, mais `security-auditor` se a mudança tocar autenticação, rede, entrada externa, segredos, permissões ou o harness.
- **Gate 4:** `verify` completo verde, `VEREDITO: PASS` do revisor independente e pedido explícito de permissão ao usuário antes de abrir o PR.

## Continuação em Ondas (`same-repo`) com Sync Ledger

Quando uma spec longa for dividida em ondas (`wave` N -> `wave` N+1) em sessões isoladas no mesmo repositório/worktree, coordene o estado fora do Git usando `../../scripts/spec_sync.py` (`plugin/scripts/spec_sync.py`):

1. **Inicializar e atualizar a onda N:** execute `python ../../scripts/spec_sync.py init --correlation-id <id> --mode same-repo --participant wave-<N> --role wave --repo <slug> --repo-path <abs> --branch <branch> --wave <N> --feature <feature>` e, ao concluir a onda com `verify` verde, registre `update --status WAVE_READY --verify-passed true` (ou `WAVE_DONE`).
2. **Despachar a onda N+1:** execute `python ../../scripts/spec_sync.py dispatch --correlation-id <id> --target-repo <slug>` para preparar o despacho da próxima onda (`--transport claude`, correlacionado por `correlation_id`, com retomada via `claude --resume <session_id>`).
3. **Aguardar em background (zero tokens):** na sessão coordenadora, rode `python ../../scripts/spec_sync.py watch --correlation-id <id> --until WAVE_DONE --timeout 1800` em background com `NotificationTimeoutSeconds` explícito. O processo mantém `fullyIdle: false` no hook `Stop` (`ADR-0050`), evitando disparo prematuro de `verify --fast` e bloqueio indefinido.
4. **Validar paridade e retomada:** antes de avançar ou abrir PR, valide `python ../../scripts/spec_sync.py parity --correlation-id <id> --target-wave <N+1>` (`PARITY VALID`). Se a sessão coordenadora encerrar ou o watcher expirar, gere a instrução determinística de retomada com `python ../../scripts/spec_sync.py resume-hint --correlation-id <id>`.

## Memória de Progresso

`specs/<feature>/progress.md` é a memória entre sessões (modelo em `resources/progress.md`). Registre estado e decisões, nunca logs. Atualize ao fim de cada fase e antes de compactar o contexto; ao retomar, leia-o primeiro, junto com a spec.

## Contrato de Saída

- `requirements.md`, `design.md`, `tasks.md` e `progress.md` em `specs/<feature>/`.
- Saída real do validador em cada gate e registro da aprovação do usuário em `progress.md`.
- Saída real do `verify` completo.
- Relatório do revisor independente com `VEREDITO: PASS`.

## Checklist

- [ ] Gates 1, 2 e 3 com `SPEC VALID` e aprovação explícita do usuário
- [ ] Cada critério de aceite rastreável até um teste
- [ ] `verify --fast` verde entre tarefas e `verify` completo verde no fim
- [ ] Nenhum arquivo fora do escopo e nenhum gate afrouxado
- [ ] Revisão feita em contexto independente do autor
