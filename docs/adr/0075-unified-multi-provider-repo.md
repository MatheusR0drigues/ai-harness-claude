# ADR-0075: Repositório Único Multi-Provedor (Antigravity + Claude Code), CLI `uvx` `stdlib-only` e Depreciação em 2 Ondas do Espelho `ai-harness-claude`

- Data: 2026-12-29
- Status: Aceito (complementa `ADR-0004`, `ADR-0009`, `ADR-0014`, `ADR-0022`, `ADR-0033`, `ADR-0038`, `ADR-0061`, `ADR-0063`, `ADR-0065`, `ADR-0066` e `ADR-0074`)

## Contexto

Até a versão `0.25.0`, o `ai-harness` operava com uma fonte canônica focada em **Google Antigravity** e derivava o suporte a **Claude Code** por transpilação unidirecional (`tools/export_claude.py`) para um repositório espelho (`ai-harness-claude`), acoplando inclusive `tools/install.py --dialect claude` a uma exportação temporária em disco. Esse modelo trouxe quatro limitações operacionais:

1. **Inviabilidade de times mistos em um único consumidor:** repositórios em que parte da equipe usa Google Antigravity e parte usa Claude Code precisavam escolher um único espelho ou manter dois kits duplicados.
2. **Acoplamento de manutenção por patch textual (`_must_replace`):** toda evolução no runtime canônico exigia espelhar patches manuais em `tools/export_claude.py` e duplicar ciclos de validação.
3. **Ausência de distribuição direta via `uvx` / PyPI `stdlib-only`:** consumidores precisavam clonar o repositório inteiro para executar `scripts/harness/cli.py init`, sem ponto de entrada Python empacotável.
4. **Custo de extensibilidade para novos provedores:** sem um registro formal de dialetos dentro do runtime principal, futuros adaptadores (`cursor`, `codex`) tenderiam a replicar o padrão de transpilação por espelho.

Ao mesmo tempo, qualquer unificação deve respeitar restrições invioláveis do harness:

- **Zero edições em `scripts/harness/cli.py` (`ADR-0009`):** `cli.py` é a raiz de recuperação editável apenas pelo humano fora de sessões de agente. A auditoria do código confirmou que `cli.py` já encaminha todos os argumentos de `hook`/`verify`/`doctor`/`init` intactos, já implementa `block_pre` dual-provider (JSON `deny` + exit `0` para `antigravity`/vazio e `stderr` + exit `2` para `claude`) e já inclui `dialect.py`, `payload.py`, `hook.py`, `guards.py`, `config.py`, `check_tamper.py`, `check_structure.py` e `doctor.py` em `PROTECTED_MODULES` / tamper baseline.
- **Zero edições em `.agents/hooks.json`, `harness/core.toml` e `.github/workflows/*`** nesta entrega.
- **Zero novas dependências externas** (nem em runtime nem em `[build-system]`), mantendo o runtime `100%` `stdlib-only` e `uv sync --locked` funcional offline.

## Decisão

1. **Arquitetura Unificada por Repositório Consumidor (`.harness/` Único + Ponteiros por Provedor):**
   - Promover **Google Antigravity** e **Claude Code** a provedores de primeira classe no mesmo repositório `ai-harness`, selecionáveis via `--agent antigravity|claude|all|auto` em `scripts/harness/init.py` e persistidos em `[project].providers` no `.harness/config.toml` (padrão retrocompatível `["antigravity"]` quando ausente).
   - Gravar um único `.harness/` no consumidor (`runtime/`, `core.toml`, `config.toml`, `baseline.json`, `catalog.toml`, `mcp-catalog.toml`, `packs/`) e projetar ponteiros limpos por provedor:
     - **Antigravity:** `.agents/{rules,agents,skills,hooks.json}` (`CWD = .agents/`, sem aspas duplas per `ADR-0004`).
     - **Claude Code:** `.claude/{rules/{core,project,packs},agents,skills,settings.json}` (`"${CLAUDE_PROJECT_DIR}/.harness/runtime/cli.py"` per `ADR-0033`) + ponte mínima `CLAUDE.md` contendo `@AGENTS.md`, mantendo `AGENTS.md` canônico neutro (`<= 150` linhas, `< 24_000` bytes) como fonte única (compatível com Claude Code nativo `>= v2.1.277` e superfícies Bedrock/Vertex/Foundry).
     - **Times mistos (`--agent all`):** projeta simultaneamente `.agents/` e `.claude/` compartilhando `.harness/` e `AGENTS.md`.

2. **Registro Extensível `DialectAdapter` Dentro de `scripts/harness/dialect.py` (`0` Edições em `cli.py`):**
   - Evoluir `scripts/harness/dialect.py` (`ADR-0022`) para abrigar o protocolo `DialectAdapter`, `SUPPORTED_PROVIDERS = ("antigravity", "claude")`, `AntigravityDialect`, `ClaudeDialect`, `get_dialect`, `register_dialect` e `detect_providers` — sem adicionar novo módulo ao import-path protegido de `cli.py`.
   - Declarar no registro o mapeamento semântico de tiers (`fast`, `balanced`, `frontier`) e ferramentas dos `5` subagentes (`antigravity`: `flash` / `Gemini Helium (High)` / `inherit`; `claude`: `haiku` / `sonnet` / `inherit`) e preservar `100%` dos aliases retrocompatíveis de nível de módulo.
   - Incorporar em `ClaudeDialect.guidance_set` a validação anti-traversal, anti-symlink e anti-junction NTFS de diretivas `@<path>` em `CLAUDE.md` (`1` nível).

3. **Runtime Dual-Provider Fail-Closed (`payload.py`, `hook.py`, `guards.py`, `research_guard.py`):**
   - `payload.py` normaliza payloads nativos de `antigravity` (`toolCall`) e `claude` (`tool_name`/`tool_input`, `stop_hook_active`) no mesmo `Event` em modo fail-closed.
   - `hook.py` despacha respostas nativas por provedor e envolve `PreToolUse` em `try/except BaseException` devolvendo negação explícita do provedor alvo (`antigravity`: exit `0` + JSON `deny`; `claude`: exit `2` + `stderr`) em qualquer erro interno.
   - `guards.py` mantém as `10` guardas agnósticas de provedor, promove `"Write"` em `FULL_WRITE_TOOLS` e protege nativamente `~/.claude/`, `$CLAUDE_CONFIG_DIR`, `.mcp.json` na raiz do projeto, `.claude/settings*.json`, `.claude/rules/{core,packs}/` e `.claude/{.mcp.json,mcp.json,mcp_config.json}`.
   - `harness/packs/research-guard/scripts/research_guard.py` suporta `--agent claude` e payloads `tool_name`/`tool_input` nativamente com saída fail-closed (exit `2` + `stderr` em negações).

4. **Sensores Multi-Provedor e Evolução Controlada de `check_structure.py`:**
   - `check_tamper.py` monitora e gera digests canônicos (entradas do kit) para todos os arquivos de hooks ativos/presentes (`.agents/hooks.json` e/ou `.claude/settings.json`), preservando `version: 2`.
   - `check_structure.py` audita todos os provedores ativos no repositório (`.agents/` e/ou `.claude/`, `AGENTS.md` e/ou `CLAUDE.md`), mantendo bloqueio estrito de `.kiro`, `.codex`, `AP-001`..`AP-006`, `{{`, `PRIVATE_TOKEN_HASHES`, `plugin/hooks.json`, `mcp_config.json` e diretórios `.claude`/`.kiro`/`.codex` dentro de `plugin/` (`PLUGIN_FORBIDDEN_DIRS`). A regex `LEAK_TERMS` deixa de bloquear a menção textual `.claude` em skills e templates porque Claude Code passa a ser provedor de primeira classe deste repositório.
   - `doctor.py` audita todos os provedores ativos e incrementa `KIT_VERSION = "0.26.0"`.

5. **Empacotamento Python `stdlib-only` para `uvx` / PyPI e Atualização de `tools/install.py`:**
   - Adicionar pacote `src/ai_harness/` (`__init__.py`, `cli.py`, `_build_backend.py`) com `[project.scripts] ai-harness = "ai_harness.cli:main"`, `[project] dependencies = []` e `[build-system]` in-tree `stdlib-only` (`requires = []`, `build-backend = "ai_harness._build_backend"`, `backend-path = ["src"]`) implementando PEP 517 e PEP 660 (incluindo `build_wheel`, `build_sdist` e `build_editable` com bundle `_kit/` contendo `scripts/harness/`, `harness/`, `plugin/` e `docs/adr/0000-template.md`, para `uv sync --locked` e `uv build` offline).
   - Atualizar `tools/install.py` para aceitar `--agent antigravity|claude|all|auto` (mantendo `--dialect` como alias retrocompatível) e delegar diretamente a `scripts/harness/init.py`, eliminando a transpilação em diretório temporário via `export_claude.export_tree()`.

6. **Plano de Depreciação em 2 Ondas do Espelho `ai-harness-claude`:**
   - **Onda 1 (v0.26.0 — esta entrega):** `tools/export_claude.py`, `tools/claude_dialect.py`, `tools/_claude_templates.py` e `.github/workflows/sync-mirrors.yml` permanecem operacionais e cobertos por `tests/harness/test_export_claude.py` (`0` edições em `.github/workflows/*`), mas são formalmente declarados **depreciados** em favor do repositório único `ai-harness` (`--agent claude` / `--agent all`).
   - **Onda 2 (release futuro dedicado, mediante autorização explícita do mantenedor humano):** após migração dos consumidores existentes e aviso de encerramento no espelho `ai-harness-claude`, remover `.github/workflows/sync-mirrors.yml` (ação autorizada pelo humano), remover `tools/export_claude.py` / `tools/claude_dialect.py` / `tools/_claude_templates.py` e arquivar o repositório espelho em modo somente leitura apontando para `ai-harness`.

7. **Justificativa Formal (`ADR-0014`) para Alteração de Arquivos Protegidos por `harness/baseline.json`:**
   - **`scripts/harness/dialect.py`:** introdução do registro extensível `DialectAdapter` com `AntigravityDialect` e `ClaudeDialect`, tiers semânticos e `guidance_set` anti-traversal.
   - **`scripts/harness/config.py`:** adição da chave opt-in `[project].providers` e `SUPPORTED_PROVIDERS`.
   - **`scripts/harness/payload.py`:** suporte nativo dual-provider (`antigravity` e `claude`) com normalização fail-closed.
   - **`scripts/harness/hook.py`:** despacho de contratos de saída por provedor e envoltório fail-closed `try/except BaseException` em `PreToolUse`.
   - **`scripts/harness/guards.py`:** promoção de `"Write"` em `FULL_WRITE_TOOLS` e proteção nativa de `~/.claude/`, `$CLAUDE_CONFIG_DIR` e `.claude/{.mcp.json,mcp.json,mcp_config.json}` em `privileged_config`.
   - **`scripts/harness/init.py`:** adição de `--agent antigravity|claude|all|auto`, projeção multi-provedor sob `.harness/` único, transformação de regras/agentes/hooks Claude, ponte `CLAUDE.md` (`@AGENTS.md`) e `--sync-config` para `[project].providers`.
   - **`scripts/harness/check_tamper.py`:** cálculo e verificação de digests canônicos para todos os arquivos de hooks ativos (`.agents/hooks.json` e/ou `.claude/settings.json`).
   - **`scripts/harness/check_structure.py`:** validação multi-provedor (`.agents/` e/ou `.claude/`, `CLAUDE.md` `@import`) e evolução controlada de `LEAK_TERMS` mantendo `PLUGIN_FORBIDDEN_DIRS` e `PRIVATE_TOKEN_HASHES`.
   - **`scripts/harness/doctor.py`:** auditoria multi-provedor e incremento SemVer `KIT_VERSION = "0.26.0"`.
   - **`scripts/harness/catalog.py`:** inclusão de `".harness"` em `IGNORED_DIRS` para que `--recommend` em repositórios já inicializados não classifique `.harness/runtime/*.py` como projeto Python.
   - Conforme a `ADR-0014` e `OWASP ASI03`, nenhum agente edita `harness/baseline.json`, `scripts/harness/cli.py`, `harness/core.toml`, `.agents/hooks.json` ou `.github/workflows/*`: o refresh dos hashes via `uv run python scripts/harness/check_tamper.py --update` ocorre em etapa exclusiva `- _Executor: humano_` (`WAITING_HUMAN`) antes do gate final `verify.py`.

## Alternativas Consideradas

- **Manter dois repositórios separados sincronizados por `tools/export_claude.py`:** descartada por impedir times mistos no mesmo consumidor, duplicar manutenção via patches textuais frágeis e dificultar a adoção de futuros provedores.
- **Criar um subpacote `scripts/harness/dialects/` e atualizar `cli.py:PROTECTED_MODULES`:** descartada por exigir edição em `scripts/harness/cli.py` (violando `ADR-0009`).
- **Usar `hatchling` ou `setuptools` no `[build-system]` para empacotar o CLI `uvx`:** descartada por introduzir dependências externas de build, violando o compromisso `stdlib-only` e de `0` dependências novas.
- **Remover `tools/export_claude.py` e `.github/workflows/sync-mirrors.yml` imediatamente na v0.26.0:** descartada por quebrar consumidores legados sem janela de transição e por exigir edição em `.github/workflows/*` fora do escopo autorizado.
- **Duplicar o diretório `.harness/` dentro de `.agents/` e `.claude/`:** descartada por criar drift de runtime, baselines divergentes e duplicação desnecessária em times mistos.

## Consequências

- **Segurança (`OWASP LLM01 / LLM02 / LLM03 / LLM05`, `ASI01 / ASI02 / ASI03`, `MCP03 / MCP09 / MCP10`):**
  - `PreToolUse` reforçado com `try/except BaseException` fail-closed para ambos os provedores, proteção nativa de `~/.claude/` e `.claude/*mcp*.json`, `@import` anti-traversal/symlink/junction em `CLAUDE.md`, `0` dependências novas no build PEP 517 e preservação integral da raiz `cli.py` e do controle humano sobre `harness/baseline.json`.
- **Operação e Manutenção:**
  - Consumidores podem adotar Antigravity, Claude Code ou times mistos (`--agent all`) com um único `.harness/` e um único `AGENTS.md`, instaláveis via `ai-harness init` (`uvx`) ou `tools/install.py --agent`.
  - Novos provedores futuros (`cursor`, `codex`) podem ser adicionados implementando `DialectAdapter` em `scripts/harness/dialect.py` com especificação e ADR próprias, sem reescrever `init.py`, `guards.py` ou `cli.py`.
  - A versão SemVer MINOR avança de `0.25.0` para `0.26.0`, mantendo coexistência retrocompatível da Onda 1 até a execução planejada da Onda 2.
