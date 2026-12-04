# Changelog

Todas as mudanças notáveis neste projeto são documentadas neste arquivo.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o versionamento segue [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [Não lançado]

### Alterado

- **Worktree opcional (`scripts/harness/guards.py`, [ADR-0039](docs/adr/0039-optional-worktree.md)):** a guarda `git_workflow` deixa de exigir `git worktree` vinculada. Edição, `commit`, subcomandos de histórico e `push` passam a ser permitidos no checkout principal em branch de feature; `main`/`master` continuam bloqueadas em qualquer checkout e worktrees (`../wt-*`, `.claude/worktrees/`, `~/.claude/claude/worktrees/`) seguem funcionando como antes. Regras, skill `git-worktree-flow` e documentação atualizadas.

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
