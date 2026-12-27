# ADR-0071: Endurecimento de privacidade, MCP e FinOps determinístico de contexto

- Date: 2026-12-27
- Status: Accepted (complementa [ADR-0014](0014-tamper-detection-baseline.md))

## Context

A evolução do `ai-harness` demandou fechamento determinístico (`US$ 0,00`, `stdlib-only`) em três superfícies de risco e custo ainda não cobertas pelos sensores e regras existentes:

- **Privacidade criptográfica em código e notebooks:** identificadores de PII de baixa entropia (`cpf`, `cnpj`, `cep`, `ssn`, `phone`, `telefone`, `celular`) continuavam passíveis de hash simples sem chave secreta (reversível por força bruta ou tabela arco-íris), e faltava bloqueio automatizado para os modos FPE `FF3` e `FF3-1`, retirados pelo NIST SP 800-38G Rev. 1 (2nd Public Draft, `2025-02-03`) devido a vulnerabilidades na estrutura de *tweak*.
- **RAG/GraphRAG e protocolo MCP:** faltavam diretivas explícitas contra o colapso de entidades por `[REDACTED]` em grafos, contra o risco de reconstrução de texto via inversão de embeddings (`Vec2Text`), contra mutações silenciosas de catálogo MCP (*MCP Rug Pull* / *Tool Shadowing* sob `MCP03`) e contra a captura de segredos em contexto via *Form Mode* (proibida pela especificação MCP `2025-11-25` / `SEP-1036`).
- **FinOps e carregamento silencioso de contexto:** `AGENTS.md` e sua versão exportada `CLAUDE.md` validavam apenas o teto de `<= 200` linhas (permitindo arquivos `>= 24000` bytes sujeitos a truncamento silencioso), regras condicionais com `globs:` ou `paths:` vazios ou com curingas YAML sem aspas (`*`, `?`, `[`, `{`) degradavam para carregamento global em todo turno, e a troca de modelo no meio da sessão (*mid-session*) invalidava `100%` do prefixo em *KV/Prompt Cache*.

## Decision

1. **Novas regras `stdlib-only` em `scripts/harness/check_code_risks.py`:**
   - **`unkeyed-pii-hash`:** bloquear chamadas a `hashlib` (`sha256`, `sha512`, `sha384`, `sha1`, `md5`, `new`) em Python/notebooks (`.py`, `.pyi`, `.ipynb`) e `createHash(...)` em JS/TS combinadas na mesma linha com identificadores de PII de baixa entropia (`cpf`, `cnpj`, `cep`, `ssn`, `phone`, `telefone`, `celular`) sem `hmac` ou `hkdf`, orientando no `HINT` a substituição por `HMAC-SHA256` ou `HKDF` com chave fora do código em cofre ou variável de ambiente (mantendo suporte ao marcador `code-risk: allow` para falsos positivos comprovados).
   - **`deprecated-fpe-mode`:** bloquear referências e usos de `FF3` e `FF3-1` em Python, `.ipynb` e JS/TS sem gerar falso positivo para `FF1` ou hexadecimais, orientando no `HINT` a migração para `FF1` ou tokenização com cofre/AEAD em conformidade com o NIST SP 800-38G Rev. 1 2PD (`2025-02-03`).

2. **Diretrizes normativas de IA, GraphRAG, MCP e *Prompt Caching*:**
   - **`plugin/rules/ai-security.md` e `plugin/skills/vault-graph-rag/SKILL.md`:** exigir pseudonimização local pré-indexação tipada e numerada (`<PERSON_1>`, `<PERSON_2>`, `<ORG_1>`) com tabela de reversão em cofre isolado em vez de `[REDACTED]`; classificar embeddings derivados de texto com PII como dados sensíveis pelo risco de inversão (`Vec2Text`); exigir *hash pinning* SHA-256 de `tools/list` (`name`, `description`, `inputSchema`) na aprovação do servidor MCP (`MCP03`, anti *MCP Rug Pull* / *Tool Shadowing*) e exigir *URL Mode Elicitation* conforme MCP `2025-11-25` (`SEP-1036`, `elicitation/create` com `mode: "url"`, erro `-32042`, exibição do domínio e consentimento explícito) em vez de *Form Mode* para credenciais e pagamentos.
   - **`plugin/rules/behavior.md`:** formalizar a **Regra da Polaridade** (priorizar restrições concisas, imperativas e verificáveis no contexto quente em vez de prosa longa) e a **Estabilidade de *Prompt Caching*** (proibir troca de modelo *mid-session* na sessão principal, isolando modelos distintos exclusivamente em subagentes ou tópicos/forks separados).

3. **Travas determinísticas de FinOps de contexto em `scripts/harness/check_structure.py` e `tools/export_claude.py`:**
   - **Teto `< 24000` bytes (`AGENTS_MAX_BYTES = 24_000`):** aplicar a trava estritamente abaixo de `24000` bytes (além de `<= 200` linhas) em `AGENTS.md`, arquivos importados por ele, `harness/templates/AGENTS.md`, `plugin/rules/AGENTS.md` e nas versões exportadas `CLAUDE.md` geradas por `tools/export_claude.py` e validadas pelo `scripts/harness/check_structure.py` exportado.
   - **Bloqueio de vazamento silencioso de regras escopadas:** inspecionar o frontmatter YAML bruto antes da remoção de aspas para reprovar regras `trigger: glob` (inclusive em `harness/packs/*/rules/*.md`) com `globs:` ausente, vazio, com itens vazios ou com curingas YAML (`*`, `?`, `[`, `{`) sem aspas; no transpilador `tools/export_claude.py`, falhar com `ExportError` diante de `globs:` inválido, emitir itens de `paths:` sempre entreaspados com aspas duplas e validar no `scripts/harness/check_structure.py` exportado que `paths:` não esteja vazio, não contenha itens vazios nem curingas YAML sem aspas.

4. **Governança de integridade ([ADR-0014](0014-tamper-detection-baseline.md) / `ASI03`):**
   - Como `scripts/harness/check_code_risks.py` e `scripts/harness/check_structure.py` integram a superfície protegida por `harness/baseline.json`, nenhum agente ou subagente pode recalcular a baseline durante a implementação.
   - O refresh dos digests SHA-256 via `uv run python scripts/harness/check_tamper.py --update` permanece isolado em tarefa dedicada `- _Executor: humano_` (`WAITING_HUMAN`) antes dos gates finais.

## Consequences

- Regressões de anonimização reversível sobre PII de baixa entropia, uso de `FF3`/`FF3-1`, crescimento silencioso de `AGENTS.md`/`CLAUDE.md` acima de `24000` bytes e vazamento global de regras escopadas passam a ser bloqueados deterministicamente com custo `US$ 0,00` e saída `1`.
- As diretrizes de pseudonimização tipada/numerada, proteção contra `Vec2Text`, *hash pinning* de `tools/list`, *URL Mode Elicitation* (`SEP-1036`), Regra da Polaridade e estabilidade de *Prompt Caching* ficam consolidadas no `plugin/` sem alterar o escopo das skills de outras frentes nem os termos exclusivos do Antigravity antes da exportação.
- A integridade dos sensores e do controle `ASI03` é preservada pela exigência de atualização exclusivamente humana de `harness/baseline.json` via `scripts/harness/check_tamper.py --update`.
