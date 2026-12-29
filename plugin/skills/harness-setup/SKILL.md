---
name: harness-setup
description: "Diagnostica o porte do repositório (Perfis 1, 2 e 3), instala o harness local via cli.py init com os packs adequados e organiza as camadas Quente, Morna e Fria de contexto e contratos, validando com doctor e verify. Use ao inicializar, especializar ou migrar o harness e a arquitetura de contexto de um projeto."
---

# Configuração do Harness e Arquitetura de Contexto (`harness-setup`)

O código do harness permanece genérico; o projeto é especializado editando dados (`CLAUDE.md`, `.harness/config.toml`, `.claude/rules/` e, quando aplicável, `docs/context/`). Entreviste o humano quando houver ambiguidade; nunca adivinhe propósito, stack ou fronteiras de domínio.

## Modelo Único Standalone (Core Bundle + Packs)

O `cli.py init` (também disponível via `ai-harness init` e `tools/install.py --agent`) opera em modo único **100% standalone**, projetando o kit localmente no repositório alvo em um único `.harness/` **sem exigir plugin global pré-instalado** em `~/.claude/` ou `~/.claude/`:

- **Provedores (`--agent claude|claude|all|auto`):** selecione `claude` (projeta `.claude/`), `claude` (projeta `.claude/` e ponte `CLAUDE.md` importando `@CLAUDE.md`), `all` (times mistos com `.claude/` e `.claude/` compartilhando um único `.harness/` e `CLAUDE.md`) ou `auto` (detecta `[project].providers` ou diretórios já existentes).
- **Core Bundle (`kit-owned` em todo repositório):** `4` regras universais (`.claude/rules/{security,ai-security,behavior,testing}.md`), `5` subagentes core (`.claude/agents/{researcher,planner,implementer,code-reviewer,security-auditor}.md`) e `6` skills de workflow (`.claude/skills/{spec-fast-track,spec-driven,review,fix-bug,write-tests,git-worktree-flow}/`).
- **Packs declarativos:** além de regras, gates e hooks, cada pack selecionado em `--packs` projeta suas regras e `skills` declarados em `pack.toml` (e eventuais `agents` de packs customizados), com deduplicação automática de skills compartilhadas.

## Arquitetura de Memória em 3 Camadas (`Core`, `Scoped/Recall`, `Archival`)

Baseado em evidências de engenharia de contexto (estudo da ETH Zurich sobre arquivos de agente inflados, degradação por *Context Rot* de ~2% por 100k tokens, *Lost-in-the-Middle*, *Prefix Caching* e memória virtual em camadas), distribua o conhecimento do repositório segundo a frequência e o custo de carregamento:

| Camada | Papel Cognitivo | Onde Vive | Carregamento | Orçamento |
| :--- | :--- | :--- | :--- | :--- |
| **Camada Quente (`Core Memory`)** | Mapa topográfico, comandos exatos, propósito e stack | `CLAUDE.md` + `.claude/rules/{product,tech,structure}.md` | `always_on` (prefixo estático para *Prefix Caching*) | `CLAUDE.md <= 150` linhas (teto `200`); cada regra `always_on <= 80` linhas, sem catálogos inline |
| **Camada Morna (`Scoped / Recall Memory`)** | Armadilhas passadas, regras por camada/subdomínio e estado ativo | `.claude/rules/anti-patterns.md`, `.claude/rules/<escopo>.md`, `specs/<feature>/progress.md` | *Progressive Disclosure*: `trigger: model_decision` ou `trigger: glob` (ex.: `src/silver/**`) | Abaixo de `24000` bytes por arquivo; carregado só no escopo pertinente |
| **Camada Fria (`Archival Context`)** | Catálogo de tabelas, resumo de pipelines, integrações e histórico | `docs/context/<arquivo>.md` e `docs/adr/` | Sob demanda via `Read`, indexado na seção `## Mapa de Conhecimento` do `CLAUDE.md` | `0` tokens no prompt base até ser explicitamente lido |

> [!IMPORTANT]
> Contratos, ontologias e esquemas consumidos em **produção** por outros sistemas ou servidores MCP vivem sempre em `contracts/` ou `schemas/` na raiz do repositório — nunca dentro de `.claude/` nem misturados em `docs/context/`. Adote **Metadata & Lineage as Code** versionando catálogos, linhagem e métricas nessa Camada Fria (`docs/context/` + `contracts/`) com ponteiros enxutos no `CLAUDE.md`, evitando inchar a Camada Quente e prevenindo **Context Rot**.

## Árvore de Decisão: Os 3 Perfis de Maturidade do Repositório

Nem todo repositório precisa da mesma burocracia. Avalie **4 sinais objetivos** (subdomínios/camadas independentes, catálogo de dados/APIs que não cabe na Camada Quente, contratos externos consumidos por outros repositórios e criticidade/cadência de mudança) para recomendar um perfil e confirmar com o humano:

| Dimensão | **Perfil 1 — Essencial (Low Ceremony)** | **Perfil 2 — Engenharia Padrão (Standard)** | **Perfil 3 — Domínio Rico / Plataforma (High-Context)** |
| :--- | :--- | :--- | :--- |
| **Quando escolher** | Utilitários, scripts, CLIs internas, POCs, bibliotecas pequenas (`0`–`1` sinal) | Microsserviços, APIs, BFFs, servidores MCP, apps web (`1`–`2` sinais) | Lakehouses, monólitos modulares, plataformas multi-domínio e projetos BI complexos (`3`–`4` sinais) |
| **Camada Quente (`always_on`)** | `CLAUDE.md` (`<= 100` linhas) + `tech.md` + `product.md` (1 parágrafo) + `structure.md` enxuto | `CLAUDE.md` + `product.md`, `tech.md`, `structure.md` completos | `CLAUDE.md` como roteador estrito + `product.md`, `tech.md`, `structure.md` concisos (zero tabelas extensas inline) |
| **Camada Morna (`Scoped / Recall`)** | `anti-patterns.md` + regras dos packs ativos | `anti-patterns.md` + regras dos packs ativos | `anti-patterns.md` + packs + regras segmentadas por `trigger: glob` (`.claude/rules/<camada>.md`) |
| **Camada Fria (`docs/context/`)** | Nenhuma (evite pastas extras) | Apenas `docs/adr/` quando houver decisão arquitetural | `docs/context/` estruturado (`pipeline-summary.md`, `data-catalog.md`, `integrations.md`) + `docs/adr/` |
| **Contratos externos** | N/A | `contracts/` ou `schemas/` na raiz, se aplicável | Obrigatório isolar em `contracts/` ou `schemas/` |
| **Especialistas locais** | Não necessário | Opcional | Recomendado via [create-specialist](../create-specialist/SKILL.md) em `.claude/agents/<dominio>-architect.md` |
| **Fluxo predominante** | Tier 0 e Tier 1 (`spec-fast-track`, sem pasta em `specs/`) | Tier 1 no dia a dia; Tier 2 (`specs/<feature>/`) em mudança de contrato/segurança/`>5` arquivos | Tier 1 para ajustes pontuais; Tier 2 (`specs/<feature>/`) para novas pipelines, tabelas, contratos ou refatorações amplas |

## Packs Disponíveis

| Pack | Quando ativar | O que adiciona |
| :--- | :--- | :--- |
| `python` | Código Python | `ruff`, `pyright` em modo strict, `pytest`, auditoria de dependências, determinismo de testes, verificação de comentários e regras contra `eval`, `exec`, `pickle` e `verify=False` |
| `node` | Código JavaScript ou TypeScript | Lint, checagem de tipos, testes e auditoria de dependências |
| `web-ui` | Interfaces web | Regra de UI com tokens DTCG, contraste WCAG 2.2 AA (`4.5:1` / `3:1`), paleta acessível, Core Web Vitals e 3 skills (`dtcg-design-tokens`, `dataviz-accessibility-darkmode`, `frontend-visual-craft`) |
| `web-bff` | BFF e sessões OAuth/OIDC web | Regra BFF (`web-bff.md`) com cookies `__Host-`, `HttpOnly; Secure; SameSite=Lax`, CSRF, proibição de tokens em `localStorage` e 2 skills (`modular-monolith-bff`, `auth-bff-oauth`) |
| `research-guard` | Pesquisa com fontes restritas | Hook `PreToolUse` adicional que limita busca e leitura web às fontes aprovadas em `docs/links.txt` (sem skills acopladas; combine com `vault-graph-rag` via `--skills` se necessário) |
| `data-engineering` | Pipelines PySpark / SQL / Delta | Regra `data-engineering.md` (invariante `entrada == limpos + quarentena`, lógica `NULL`, LGPD, *Functional Core*, ponteiros de skills), gate estático estendido `spark-antipatterns` (`.py`/`.ipynb`/`.sql`) e 2 skills (`medallion-lakeflow`, `spark-delta-optimization`) |
| `data-contracts` | Contratos ODCS e *schema drift* | Regra `data-contracts.md` (`trigger: glob`), gate `data-contracts-sanity` (ODCS v3.x e contratos híbridos/sidecars `.sha256`) e 2 skills (`data-contracts-odcs`, `schema-drift-gatekeeper`) para contratos declarativos e bloqueio de quebra de esquema |
| `databricks` | Plataforma Databricks Lakehouse | Regra `databricks.md` (`trigger: glob`), gate `dabs-sanity` (DABs, Serverless, FinOps, LGPD, Lakeflow Connect, System Tables) e 3 skills (`dataops-ci-cd`, `medallion-lakeflow`, `spark-delta-optimization`) |
| `api-contracts` | Contratos JSON Schema, OpenAPI e cross-repo | Regra `api-contracts.md` (`trigger: glob`), gate `contract-hashes` (SHA-256 LF) e 3 skills (`json-schema-cross-repo`, `openapi-contract-first`, `cross-repo-handoff`) |
| `bi-pbip` | Projetos Power BI (`.pbip`/`.tmdl`) | Regra `bi-pbip.md` (PBIP/DAX/Dataviz), gate `pbip-sanity` (indentação `.tmdl` por tab e detecção de PII em filtros JSON salvos) e 2 skills (`powerbi-pbip-tmdl`, `dataviz-accessibility-darkmode`) |
| `terraform` | Infraestrutura como Código (`.tf`/`.hcl`) | Regra Terraform/OpenTofu agnóstica de nuvem, gate estático `terraform-sanity`, hook `PreToolUse` (`terraform_guard.py`) e skill `terraform-iac` |
| `azure-cloud` | Microsoft Azure, Entra ID e Fabric | Regra `azure-cloud.md` (`trigger: model_decision`) e 2 skills (`entra-fabric-oidc`, `azure-terraform-waf`) para Azure WAF/CAF, Terraform AVM e identidade federada OIDC sem segredos estáticos |
| `ai-engineering` | Agentes LLM, MCP e RAG | Regra `ai-engineering.md` (`trigger: model_decision`) e 3 skills (`anthropic-claude-api`, `mcp-governance`, `secure-rag-design`) para Messages API, governança MCP e RAG seguro |
| `github` | Automação e CI/CD GitHub | Regra `github.md` (`trigger: glob`), gate `github-workflows-lint` e skill `pipeline-ci-cd` para workflows GitHub com OIDC, SHA-40 e FinOps (combine com `dataops-ci-cd` via `--skills` em dados) |
| `release-craft` | Padronização de releases e changelogs | Regra `release-craft.md`, gate rápido `changelog-sanity` (`CHANGELOG.md`) e 2 skills (`conventional-commits-pr`, `changelog-patch-notes`) |
| `chatbot-agents` | Chatbots agênticos em produção | Regra `chatbot-agents.md`, protocolos MCP/AG-UI, CaMeL, evals `pass^k` e 6 skills (`chatbot-context-memory`, `chatbot-agent-loop`, `chatbot-protocols-hitl`, `chatbot-evals-llmops`, `mcp-governance`, `secure-rag-design`) |

## Passos

1. **Diagnosticar o repositório, classificar o Perfil (1, 2 ou 3) e revisar MCPs recomendados (opt-in).** Execute `python <ai-harness>/scripts/harness/cli.py init --recommend --target <repo> --json` (somente leitura) para inspecionar sinais objetivos de stack/arquitetura e revise com o humano o **Perfil** (`1`, `2` ou `3`), os packs recomendados entre os `16` disponíveis e eventuais skills `standalone` (`--skills`), confirmando gerenciador de pacotes, comandos de teste e restrições de segurança.
   - Em projetos multi-repositório (com `docs/context/ecosystem-contracts.md`) ou ciclos de auditoria e hardening do ecossistema, avalie incluir opcionalmente via `--skills` as skills `standalone` `ecosystem-audit-triage` e `ecosystem-delivery-orchestrator`.
   - **Revisão opt-in de MCPs (`recommended_mcps`, `snippets` e `trifecta_audit`):** o mesmo payload `--json` lista os servidores MCP curados recomendados (`recommended_mcps`), `snippets` prontos por cliente e a pré-checagem de Tríade Letal (`trifecta_audit`). Apresente essas recomendações ao humano aplicando [mcp-governance](../mcp-governance/SKILL.md) quando houver servidor ativo ou solicitado.
   - **Proibição estrita (`MCP09`):** agentes **nunca** criam, editam ou removem automaticamente arquivos de configuração MCP (como `mcp_config.json`, `.claude/mcp_config.json`, `.mcp.json` ou arquivos de usuário do cliente), e `cli.py init` jamais grava configurações MCP; qualquer habilitação em disco é ato manual opt-in exclusivo do humano.
2. **Simular a instalação (`cli.py init --dry-run`).** Confirme com o humano o caminho do clone do `ai-harness` e do repositório alvo e rode:

   ```bash
   python <ai-harness>/scripts/harness/cli.py init --target <repo> --agent claude|claude|all|auto --packs <lista> --dry-run
   ai-harness init --target <repo> --agent all --profile <1|2|3> --packs <lista> --skills <lista> --dry-run
   python <ai-harness>/tools/install.py --target <repo> --agent <claude|claude|all|auto> --dry-run
   ```

   `<lista>` em `--packs` é separada por vírgulas entre os `16` packs disponíveis (por exemplo `python,web-bff`); omita `--packs` e `--skills` se nenhum item adicional se aplicar (o Core Bundle standalone de `4` regras, `5` agentes e `6` skills é projetado mesmo sem packs). Em repositórios existentes com `.harness/config.toml` (ou `harness.toml` legado, migrado automaticamente para `.harness/config.toml`), omitir `--profile`, `--packs` ou `--skills` preserva o arquivo existente; use `--sync-config` apenas quando quiser atualizar `.harness/config.toml` mantendo comentários. Mostre ao humano o plano de arquivos que serão gravados. Quando o Sinal de harness próprio está presente, execute o roteiro de [adocao.md](resources/adocao.md) antes do `init` sem `--dry-run`, nas fases Inventário, Decisões, Aplicação e Verificação.
3. **Instalar o kit local standalone.** Com aprovação, execute o mesmo comando sem `--dry-run` para projetar `.harness/` (runtime sem `init.py`/`catalog.py`, `.harness/core.toml`, `.harness/baseline.json`, `.harness/catalog.toml` e `.harness/packs/<pack>/` sem `rules/`), Core Bundle (`4` regras, `5` subagentes core, `6` skills de workflow), skills do perfil e os itens dos packs e `--skills` habilitados (com resolução transitiva de `requires_skills`). Use `--force` apenas com autorização explícita do humano para atualizar arquivos `kit-owned`.
4. **Preencher a Camada Quente (`Core Memory`) proporcional ao Perfil.**
   - Substitua todo "A definir" em `.claude/rules/product.md`, `.claude/rules/tech.md` e `.claude/rules/structure.md` respeitando o teto enxuto (`<= 80` linhas cada).
   - No **Perfil 1**, mantenha `product.md` em 1 parágrafo e não adicione detalhes redundantes.
   - No `CLAUDE.md`, preencha `## Projeto`, `## Stack`, `## Comandos` e `## Mapa de Conhecimento`, mantendo o arquivo em até `150` linhas (`200` no máximo) como roteador puro, sem catálogos inline.
5. **Configurar a Camada Morna (`Scoped / Recall Memory`).**
   - Mantenha `.claude/rules/anti-patterns.md` (`trigger: model_decision`) como catálogo ativo de falhas evitáveis.
   - No **Perfil 3** (e quando houver subdomínios isolados no **Perfil 2**), crie regras por escopo em `.claude/rules/<camada>.md` com `trigger: glob` e `globs` estrito usando o Template 1 de [context-templates.md](resources/context-templates.md). Valores de frontmatter com `: ` devem vir entre aspas duplas e cada arquivo deve permanecer abaixo de `24000` bytes.
6. **Estruturar a Camada Fria (`docs/context/`) e Contratos (`contracts/` ou `schemas/`).**
   - Apenas para **Perfil 3**: instancie somente os arquivos necessários em `docs/context/` (`pipeline-summary.md`, `data-catalog.md`, `integrations.md`) a partir dos Templates 2–4 de [context-templates.md](resources/context-templates.md) e indexe cada arquivo na seção `## Mapa de Conhecimento` do `CLAUDE.md` dizendo exatamente **quando** o agente deve lê-lo.
   - Isole qualquer schema, ontologia ou contrato consumido em produção por outros sistemas em `contracts/` ou `schemas/` na raiz do projeto.
7. **Migrar contexto legado (quando aplicável).** Se o repositório já possuir pastas ad-hoc (`memory/`, `context/`, `knowledge/` ou pastas de outros agentes), aplique a **Tabela de Mapeamento para Migração** de [context-templates.md](resources/context-templates.md) e remova duplicatas obsoletas após confirmar com o humano.
8. **Avaliar subagente especialista local (Perfil 3).** Em plataformas ou domínios ricos que dependam de MCP, ontologia interna ou regras profundas de stack, avalie com o humano criar `.claude/agents/<dominio>-architect.md` seguindo a skill [create-specialist](../create-specialist/SKILL.md).
9. **Configurar `.harness/config.toml`, revisar hooks e registrar ADR.**
   - Ajuste `[project].name`, `[packs].enabled`, `[secrets].extra_patterns` (sem valores reais) e gates da stack em `.harness/config.toml` (lista `argv`, `fast = true` apenas nos rápidos), sem enfraquecer `.harness/core.toml`.
   - Revise `.claude/settings.json`: comando `python "${CLAUDE_PROJECT_DIR}/.harness/runtime/cli.py" hook <evento> --agent claude` (`python3` em Unix se `python` não for Python 3; instalações antigas migram com `python scripts/harness/cli.py init --force`). Nunca edite hooks sem aprovação explícita do humano.
   - Registre o perfil escolhido, packs ativos e convenções de contexto/contratos em `docs/adr/` (nos Perfis 2 e 3).
10. **Validar nos sensores.** No repositório alvo, execute `python .harness/runtime/doctor.py`, `python .harness/runtime/check_structure.py` e `python .harness/runtime/verify.py`. Todos devem retornar código `0` (incluindo verificação de integridade de ponteiros no `CLAUDE.md`); apresente a saída real.

## Contrato de Saída

- Perfil selecionado (**Perfil 1**, **Perfil 2** ou **Perfil 3**) com justificativa objetiva pelos 4 critérios.
- Lista de arquivos gravados pelo `init` (`.harness/`, Core Bundle de `4` regras, `5` agentes e `6` skills + packs ativos em `.harness/config.toml`).
- Camada Quente (`CLAUDE.md`, `product.md`, `tech.md`, `structure.md`) sem "A definir" e dentro do orçamento de linhas/bytes.
- Camada Morna (`trigger: glob`) e Camada Fria (`docs/context/` + `contracts/`/`schemas/`) criadas ou migradas quando **Perfil 3**, devidamente indexadas no `CLAUDE.md`.
- ADR registrada em `docs/adr/` e saída real de `doctor.py`, `check_structure.py` e `verify.py` com código `0`.
