# Política de Segurança (`ai-harness`)

A segurança do **ai-harness** combina controles determinísticos em tempo de execução (guardas e hooks), gates estáticos em repositório e diretrizes comportamentais para agentes de IA. O mapeamento completo de ameaças, vetores OWASP LLM/ASI/MCP e limites conhecidos está documentado em [`docs/llm-threat-model.md`](docs/llm-threat-model.md).

## Arquitetura de Proteção

- **Guardas em tempo real (`scripts/harness/guards.py`):** executados no evento `PreToolUse` via `.claude/settings.json` com política *fail-closed* para impedir vazamento de segredos (`secret_in_write`), leitura/escrita de arquivos sensíveis (`sensitive_file`), adulteração de controles privilegiados (`privileged_config`), comandos destrutivos (`dangerous_shell`), egresso não autorizado (`data_egress`), exfiltração zero-click (`exfil_url`) e quebra do runtime (`harness_integrity`).
- **Integridade de controles e baseline (`harness/core.toml`, `harness/baseline.json`, `scripts/harness/check_tamper.py`):** detecta alterações não autorizadas nos arquivos protegidos do kit local por digest SHA-256 e bloqueia modificação direta da raiz de recuperação `scripts/harness/cli.py` ([ADR-0009](docs/adr/0009-lock-the-bootstrap-root.md), [ADR-0014](docs/adr/0014-tamper-detection-baseline.md)).
- **Gates determinísticos (`scripts/harness/verify.py`):** verificam segredos (`scripts/harness/check_secrets.py`), padrões de injeção e caracteres ocultos (`scripts/harness/check_untrusted.py`), riscos de execução de código (`scripts/harness/check_code_risks.py`), integridade de baseline (`scripts/harness/check_controls.py`) e estrutura do harness (`scripts/harness/check_structure.py`).
- **Regras de segurança no Core Bundle (`plugin/rules/security.md` e `plugin/rules/ai-security.md`):** cobrem proteção contra prompt injection (LLM01/ASI01), proibição de segredos e PII em código/prompts/logs/notebooks (LLM02), desserialização e execução segura (LLM05), Authorization-First RAG (LLM08), menor agência e governança MCP (ASI02/ASI03/MCP03/MCP09/MCP10).

## Reporte Responsável de Vulnerabilidades

**Não** abra issues públicas, discussões ou pull requests descrevendo vulnerabilidades exploráveis, segredos vazados ou payloads de ataque ativos.

1. Utilize o canal privado **GitHub Security Advisories** na aba **Security -> Advisories -> Report a vulnerability** do repositório oficial.
2. Inclua na descrição:
   - Componente ou guarda afetado (ex.: `scripts/harness/guards.py`, `scripts/harness/check_secrets.py`, `scripts/harness/init.py`);
   - Passos mínimos e sintéticos para reprodução (sem segredos reais, tokens ou dados pessoais);
   - Impacto estimado e versão afetada.
3. Antes de reportar um bypass nos guardas determinísticos, verifique a seção **Limites Conhecidos** em [`docs/llm-threat-model.md`](docs/llm-threat-model.md), pois os guardas atuam como camada determinística complementar e não substituem sandbox do sistema operacional nem revisão humana.

## Tratamento de Segredos

- Caso um segredo real tenha sido commitado acidentalmente em qualquer repositório consumidor, **revogue e rotacione a credencial imediatamente** antes de qualquer limpeza de histórico.
- Nunca inclua credenciais reais em testes, fixtures ou exemplos; use valores sintéticos montados dinamicamente em tempo de execução.
