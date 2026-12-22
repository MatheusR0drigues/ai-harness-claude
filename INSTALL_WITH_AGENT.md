# Instalação em 1 Prompt com Agente (`INSTALL_WITH_AGENT.md`)

Este guia permite configurar o `ai-harness` no **Claude Code** com **1 único prompt**.

## Prompt Pronto para Copiar e Colar

```text
Instale e configure o ai-harness neste repositório a partir de <caminho-do-ai-harness-claude> (alvo: <caminho-do-alvo>):
1. Rode `python <caminho-do-ai-harness-claude>/scripts/harness/cli.py init --recommend --target <caminho-do-alvo> --json` para recomendar `--profile`, `--packs` e `--skills`.
2. Mostre o resumo recomendado e peça minha confirmação antes de gravar.
3. Após aprovação, simule com `--dry-run` e execute `python <caminho-do-ai-harness-claude>/scripts/harness/cli.py init --target <caminho-do-alvo> --profile <1|2|3> --packs <lista> --skills <lista>`.
4. Siga `plugin/skills/harness-setup/SKILL.md` para preencher as camadas Quente, Morna e Fria e valide com `python .harness/runtime/doctor.py` e `python .harness/runtime/verify.py`.
```

## Fluxo Determinístico

1. Inspecione o alvo com `cli.py init --recommend --target <repo> --json`.
2. Consulte os `3` perfis, `15` packs e `49` skills em [docs/CATALOG.md](docs/CATALOG.md) e simule com `--dry-run`.
3. Aplique `cli.py init` (use `--sync-config` apenas se quiser atualizar `[project].profile`, `[packs].enabled` e `[skills].enabled` em um `.harness/config.toml` existente preservando comentários).
4. Especialize `CLAUDE.md` e `.claude/rules/project/{product,tech,structure}.md` e execute `python .harness/runtime/doctor.py` e `python .harness/runtime/verify.py`.
