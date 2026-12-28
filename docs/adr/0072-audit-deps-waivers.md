# ADR-0072: Waivers temporários e *fail-closed* para auditoria de dependências (`[[audit.exceptions]]`)

- Data: 2026-12-27
- Status: Aceito (complementa [ADR-0014](0014-tamper-detection-baseline.md))

## Contexto

Durante o rollout da versão `v0.23.0` (caso real em um repositório consumidor Python), o gate `py-audit` (`harness/packs/python/scripts/audit_deps.py`) bloqueou entregas legítimas ao detectar a vulnerabilidade `CVE-2026-137940` em `pillow==13.0.0` sem nenhuma versão corrigida publicada no PyPI (`Fix Versions` vazio).

Até então, o fluxo de auditoria exportava `uv.lock` via `uv export --frozen` e invocava `uv run --frozen pip-audit --requirement <tmp> --no-deps --disable-pip --progress-spinner off`, falhando com código `1` diante de qualquer vulnerabilidade reportada — sem mecanismo declarativo, temporário e auditável para exceções quando não há correção upstream disponível.

Adicionalmente, o desenho precisava respeitar três invariantes estruturais do `ai-harness`:

- **Isolamento `stdlib-only` de packs (`tests/harness/test_security_fitness.py`):** scripts em `harness/packs/*/scripts/` não podem importar `scripts/harness/config.py` nem bibliotecas de terceiros.
- **Retrocompatibilidade total:** repositórios sem exceções declaradas não podem sofrer mudança de comando ou formato de saída em `py-audit`.
- **Integridade da baseline ([ADR-0014](0014-tamper-detection-baseline.md) / `ASI03`):** alterações nos arquivos protegidos `scripts/harness/config.py` e `scripts/harness/doctor.py` exigem justificativa formal em ADR e atualização de `harness/baseline.json` exclusivamente por executor humano.

## Decisão

1. **D1 — Seção declarativa `[[audit.exceptions]]` sob `[audit]`:**
   - Introduzir a seção opcional `[audit]` com tabela de arrays `[[audit.exceptions]]` em `.harness/config.toml` (com fallback para `harness.toml`, seguindo a precedência `.harness/config.toml > harness.toml`).
   - Adotar o prefixo stack-agnóstico `[audit]` em `TOP_LEVEL_KEYS` de `scripts/harness/config.py`, alinhado às chaves existentes (`comments`, `determinism`, `test_integrity`) e ao prefixo de log `AUDIT EXCEPTION`.

2. **D2 — Schema estrito, validade inclusiva e teto máximo de `90` dias:**
   - **Campos obrigatórios:**
     - `id`: validado por allowlist estrita (`^(?:CVE-\d{4}-\d{4,}|GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}|PYSEC-\d{4}-\d+)$`), rejeitando prefixo `-`, espaços, caracteres de controle e duplicatas (via `id.casefold()`).
     - `reason`: string com comprimento mínimo de `10` caracteres após `.strip()`.
     - `expires_at`: string ISO `"YYYY-MM-DD"` validada por regex e `date.fromisoformat` (rejeitando datas nativas TOML sem aspas, timestamps ou datas inválidas como `2026-02-30`). A validade é **inclusiva** (`expires_at < today` falha) e sujeita ao teto máximo de **`90` dias** (`(expires_at - today).days > 90` falha em `audit_deps.py`), mantendo `config.py` livre de dependência de relógio.
   - **Campos opcionais:**
     - `package`: nome do pacote validado por regex e normalizado segundo a PEP 503 (`re.sub(r"[-_.]+", "-", name).lower()`).
     - `only_when_unfixed`: booleano com padrão `true`, bloqueando o waiver assim que existir versão corrigida publicada.
     - `adr`: caminho relativo POSIX sob o prefixo `docs/adr/` (exigindo ao menos um arquivo e rejeitando `..`, `.`, `\`, `/` inicial, prefixo de drive ou caracteres de controle).
   - **Falha de configuração:** sintaxe TOML inválida, UTF-8 inválido, chaves desconhecidas, tipos incorretos ou violação de schema levantam `ConfigError` em `config.py` e encerram `audit_deps.py` com código de saída `2` (`HARNESS CONFIG INVALID`).

3. **D3 e D5 — Execução *fail-closed* e retrocompatível em `harness/packs/python/scripts/audit_deps.py`:**
   - **Preservação sem waivers (`D5`):** quando `[[audit.exceptions]]` estiver ausente ou vazio, `audit_deps.py` preserva exatamente `audit_command(requirements)` e a saída legada.
   - **Modo JSON com waivers ativos (`D3`):** quando houver waivers declarados, `audit_deps.py` valida `expires_at` contra `today` (`expires_at < today` ou `> 90` dias) **antes** de executar qualquer subprocesso (`runner.calls == []`), exigindo `uv.lock` presente e falhando com saída `1` listando cada `id`, `expires_at` e o limite `90`.
   - **Sem interpolação de TOML em `argv` (`LLM05`):** com datas válidas, o gate executa `uv export --frozen` e `audit_json_command` (`pip-audit ... --format json --aliases --output <tmp.json>`) via `argv` fixo, `shell=False` e timeouts explícitos (`EXPORT_TIMEOUT = 120`, `AUDIT_TIMEOUT = 280`), sem interpolar nenhum valor de `[[audit.exceptions]]` na linha de comando.
   - **Verificação *fail-closed* de rede, ferramenta e JSON:** `is_missing_tool` e `is_network_error` são avaliados **antes** de abrir `<tmp.json>`, garantindo que `py-audit` nunca pule execução offline mesmo com waivers ativos. Em seguida, `parse_pip_audit_json` exige `returncode` em `(0, 1)`, arquivo existente/não vazio, JSON válido e estrutura estrita (falhando também se `returncode == 1` com `0` vulnerabilidades).

4. **D6 — Normalização `id`/`aliases`, escopo por ocorrência e precedência *fail-closed*:**
   - O matching normaliza `vuln_id` e `aliases` via `casefold()` e compara `package` (quando declarado no waiver) via normalização PEP 503.
   - Cada tupla `(package, version, vuln_id)` reportada no JSON é avaliada individualmente, impedindo cobertura parcial silenciosa sobre outros pacotes ou vulnerabilidades adicionais no mesmo pacote.
   - Em sobreposição de múltiplos waivers sobre a mesma vulnerabilidade (por exemplo, `PYSEC-*` e alias `CVE-*`), aplica-se precedência **fail-closed**: se `fix_versions` não estiver vazio e **qualquer** waiver casado tiver `only_when_unfixed = true`, o gate falha com código `1` instruindo a atualização do pacote e remoção do waiver.

5. **D4 — Observabilidade explícita (`AUDIT EXCEPTION` e `AUDIT EXCEPTION STALE`):**
   - Para cada waiver aplicado, emitir linha única no padrão `AUDIT EXCEPTION: id=<id> [package=<package>] expires_at=<YYYY-MM-DD> reason=<reason>`, com `reason` sanitizado via `" ".join(reason.split())` para impedir forjamento de linhas de log (`LLM01`).
   - Quando um waiver ativo não casar com nenhuma vulnerabilidade do `uv.lock` atual, emitir o aviso não bloqueante `AUDIT EXCEPTION STALE: id=<id> expires_at=<YYYY-MM-DD> ...`, retornando saída `0` (`DEPENDENCY AUDIT OK`) caso não haja vulnerabilidades descobertas.

6. **Isolamento `stdlib-only` e paridade garantida por testes:**
   - `harness/packs/python/scripts/audit_deps.py` não importa `scripts/harness/config.py`, mantendo isolamento `stdlib-only` verificado por `tests/harness/test_security_fitness.py`.
   - As constantes e regras de validação do schema `[audit]` são espelhadas entre `scripts/harness/config.py` e `harness/packs/python/scripts/audit_deps.py`, com paridade verificada por testes unitários determinísticos em `tests/harness/test_config.py` e `tests/harness/test_pack_python.py`.

7. **Justificativa formal ([ADR-0014](0014-tamper-detection-baseline.md)) para alteração de arquivos protegidos por `harness/baseline.json`:**
   - **`scripts/harness/config.py`:** inclusão de `"audit"` em `TOP_LEVEL_KEYS`, `AuditException`, `AuditSettings`, `_parse_audit` e `HarnessConfig.audit` para validação estática de `harness.toml` / `.harness/config.toml` pelos consumidores centrais (`verify.py`, `doctor.py`, `init.py`, `check_controls.py`).
   - **`scripts/harness/doctor.py`:** atualização SemVer de `KIT_VERSION = "0.24.0"` em sincronia com `pyproject.toml`, `plugin/plugin.json`, `CHANGELOG.md`, `README.md`, `tools/_claude_templates.py` e `tests/harness/test_version_sync.py`.
   - Em conformidade estrita com a [ADR-0014](0014-tamper-detection-baseline.md) e o controle `OWASP ASI03`, nenhum agente modifica `harness/baseline.json` nem desativa sensores: o refresh dos hashes SHA-256 via `uv run python scripts/harness/check_tamper.py --update` e a verificação final em `check_controls.py` permanecem restritos a etapa dedicada com executor humano (`- _Executor: humano_` / `WAITING_HUMAN`).

## Alternativas Consideradas

- **`[[py_audit.waivers]]` específico de stack em `TOP_LEVEL_KEYS`:** descartado para preservar convenção agnóstica de stack em `scripts/harness/config.py` e evitar proliferação de chaves raiz por ecossistema.
- **Waivers sem teto de dias ou com data nativa TOML:** descartados porque ausência de limite permite waivers perpétuos (`2099-12-31`), e tipos mistos (`date` vs `datetime`) aumentam ambiguidade de validação.
- **Passar `--ignore-vuln <id>` diretamente na CLI do `pip-audit`:** descartado por não detectar publicação posterior de `fix_versions`, não restringir o escopo a `package`, não acusar waivers *stale* e introduzir risco de injeção de flags em `argv` (`LLM05`).
- **Falhar o CI (`exit 1`) diante de waiver *stale*:** descartado pelo risco de falso bloqueio quando bases upstream (OSV/PyPI) renomeiam ou retiram advisories sem alteração no `uv.lock`.
- **Substituir incondicionalmente `audit_command` por `--format json`:** descartado para preservar 100% de retrocompatibilidade nos projetos e testes sem waivers.
- **Precedência permissiva em sobreposição de waivers (`only_when_unfixed = false` vencendo `true`):** descartada por violar o princípio *fail-closed*.

## Consequências

- **Segurança (`OWASP LLM01 / LLM02 / LLM05 / LLM10`, `ASI02 / ASI03` e `MCP`):**
  - `LLM01 / ASI01`: `reason` é normalizado em linha única e tanto o TOML quanto o JSON do `pip-audit` são tratados estritamente como dados; arquivos versionados seguem protegidos por `check_untrusted.py`.
  - `LLM02`: logs e erros emitem apenas metadados públicos do schema (`id`, `package`, `expires_at`, `reason`, `fix_versions`), sem segredos, tokens ou PII (`check_secrets.py`).
  - `LLM05`: allowlist de `id`, validação de `package` e `adr` sob `docs/adr/`, `shell=False` e `argv` fixo eliminam injeção de flags em subprocesso e *path traversal*.
  - `LLM10`: waivers vencidos ou acima de `90` dias falham antes de qualquer chamada de rede ou subprocesso (`runner.calls == []`), mantendo timeouts explícitos em `uv export` e `pip-audit`.
  - `ASI02 / ASI03`: teto de `90` dias, `only_when_unfixed = true` por padrão, isolamento `stdlib-only` em `audit_deps.py` e atualização exclusivamente humana de `harness/baseline.json` preservam a cadeia de confiança contra adulteração de controles.
  - `LLM03`, `LLM08`, `MCP03 / MCP09 / MCP10`: não se aplicam porque a mudança não envolve modelos/datasets, recuperação vetorial/RAG nem servidores ou ferramentas MCP.
- **Manutenção e operação:**
  - Bloqueios sem correção disponível (como `pillow==13.0.0` / `CVE-2026-137940`) passam a ser desbloqueados de forma rastreável e temporária, com atualização forçada automaticamente assim que `fix_versions` surgir no PyPI.
  - Como contrapartida de manutenção, alterações futuras no schema `[audit]` exigem atualização sincronizada entre `scripts/harness/config.py` e `harness/packs/python/scripts/audit_deps.py` (coberta por testes de paridade), e mudanças nos arquivos protegidos exigem pausa `WAITING_HUMAN` para `check_tamper.py --update`.
