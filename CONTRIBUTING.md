# Contribuindo para o `ai-harness`

Obrigado pelo interesse em contribuir com o **ai-harness**! Este guia descreve o fluxo de desenvolvimento local, os padrões de qualidade, como estender o catálogo (`50 skills`, `5 subagentes` core — `researcher`, `planner`, `implementer`, `code-reviewer`, `security-auditor` — e `15` packs em `harness/packs/`) e como registrar decisões arquiteturais em `docs/adr/`.

## Pré-requisitos e Ambiente Local

O runtime do kit (`scripts/harness/`, `plugin/scripts/` e `harness/packs/`) é **100% `stdlib-only`** em Python `>= 3.11` (`[project] dependencies = []`). Para desenvolver, testar e validar o repositório, utilizamos `uv` com `pytest`, `ruff` e `pyright` (modo `strict`).

```bash
# 1. Crie uma branch dedicada (nunca trabalhe direto na branch main)
git switch -c feat/minha-mudanca
#    Opcional, para trabalho em paralelo: uma worktree no lugar da troca de branch
#    git worktree add ../wt-ai-harness-minha-mudanca -b feat/minha-mudanca

# 2. Instale as ferramentas de desenvolvimento
uv sync

# 3. Verifique o ambiente e os sensores
uv run python scripts/harness/doctor.py
uv run python scripts/harness/verify.py
```

## Fluxo de Contribuição

1. **Planeje antes de codar:** leia [CLAUDE.md](CLAUDE.md) e `docs/harness-principles.md`. Mudanças simples e localizadas seguem mudanças cirúrgicas; mudanças de contrato, arquitetura ou superfície sensível exigem especificação em `specs/<feature>/` e ADR em `docs/adr/`.
2. **Escreva testes determinísticos primeiro:** novos comportamentos e correções de bug exigem testes em `tests/harness/` usando `tmp_path`, fixtures sintéticas e sem rede real, relógio real ou `sleep`. Nunca afrouxe asserções nem use `skip`/`# noqa`/`# type: ignore` sem justificativa explícita.
3. **Execute os sensores localmente:**
   - Entre tarefas: `uv run python scripts/harness/verify.py --fast`
   - Antes de abrir PR: `uv run python scripts/harness/verify.py`
   - Checagens individuais úteis:
     - `uv run pytest`
     - `uv run ruff check .` e `uv run ruff format --check .`
     - `uv run pyright`
     - `uv run python scripts/harness/check_structure.py`
     - `uv run python scripts/harness/validate_spec.py --all`
4. **Mantenha o espelho e a integridade intactos:**
   - Nunca desative ou enfraqueça hooks, guardas ou gates para passar no CI.
   - `scripts/harness/cli.py` é a raiz de recuperação protegida ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md)) e não deve ser editado em sessões automatizadas.
   - Alterações legítimas em módulos protegidos por `harness/baseline.json` exigem revisão humana e atualização explícita via `uv run python scripts/harness/check_tamper.py --update`.
5. **Abra o Pull Request:** garanta que `git diff --stat` contenha apenas arquivos do escopo, sem segredos, dados pessoais (PII) ou termos privados.

## Como Criar ou Estender Packs (`harness/packs/`)

Os packs opt-in vivem em `harness/packs/<nome>/` e seguem o esquema validado por `scripts/harness/config.py`:

1. Crie o diretório `harness/packs/<nome>/` com um manifesto `pack.toml`:
   ```toml
   [pack]
   name = "<nome>"
   description = "Descrição objetiva do pack e do domínio atendido."
   rules = ["rules/<regra>.md"]
   skills = ["<skill-do-plugin>"]
   agents = ["<agente-especialista>"]
   ```
   - `rules` declara regras com frontmatter válido (`trigger: glob`, `model_decision` ou `always_on`) e tamanho `< 24000` bytes.
   - `skills` e `agents` são opcionais, devem usar identificadores `lowercase-hyphen` (`^[a-z0-9]+(?:-[a-z0-9]+)*$`) e apontar para itens existentes em `plugin/skills/` e `plugin/agents/` (packs oficiais concentram conhecimento em skills e regras, mantendo os `5` subagentes core globais e especialistas sob demanda apenas localmente via `create-specialist`).
   - Gates opcionais do pack podem ser declarados em `[[gates]]` no mesmo `pack.toml` com scripts `stdlib-only` em `harness/packs/<nome>/scripts/`.
2. Ao adicionar um novo pack oficial, registre o identificador em `SUPPORTED_PACKS` em `scripts/harness/config.py` (`GLOBAL_AGENT_NAMES` permanece restrito aos `5` subagentes core).
3. Adicione cobertura em `tests/harness/` validando carga do `pack.toml`, projeção via `scripts/harness/init.py`, reconhecimento em `scripts/harness/check_structure.py` e diagnóstico em `scripts/harness/doctor.py`.

## Como Registrar ADRs (`docs/adr/`)

Toda mudança de arquitetura, dependência, contrato do harness ou controle de segurança deve incluir um **Architecture Decision Record (ADR)** em `docs/adr/`:

1. Copie o modelo de `harness/templates/0000-template.md` para `docs/adr/NNNN-titulo-em-kebab-case.md` usando o próximo número sequencial disponível.
2. Preencha cabeçalho (`- Date: YYYY-MM-DD`, `- Status: Accepted`) e as seções `## Context`, `## Decision` e `## Consequences`.
3. Todo caminho de arquivo citado entre crases (ex.: `` `scripts/harness/config.py` ``) em documentação deve existir no repositório para passar em `scripts/harness/check_structure.py`.
