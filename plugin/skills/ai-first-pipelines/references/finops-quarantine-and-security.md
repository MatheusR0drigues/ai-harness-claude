# Governança FinOps, Quarentena Segura, Segurança OWASP e Guarda Estático

Referência normativa das **4 alavancas FinOps**, conservação de registros, quarentena LGPD, segurança **OWASP LLM/ASI** e contrato do sensor estático `scripts/harness/check_ai_query_guard.py`.

---

## Alavanca 1 — Idempotência Criptográfica Anti-Reprocessamento

Reprocessar linhas inalteradas é a principal causa de desperdício financeiro em pipelines com LLMs.

- **Materialização obrigatória:** antes de invocar inferência, calcule `_input_hash` (`SHA-256` hexadecimal de `64` caracteres em minúsculas sobre o payload normalizado e truncado), `_prompt_version` e `_model_id`.
- **Filtro incremental obrigatório:** selecione apenas registros inéditos via **`LEFT ANTI JOIN`** ou **`MERGE`** contra a tabela publicada (apenas registros já processados com sucesso), comparando `(pk, _input_hash, _prompt_version, _model_id)`.
- **Proibição expressa:** é **proibido** executar `ai_query` sobre tabela inteira sem filtro incremental ou cláusula de contenção explícita.
- **Garantia de reexecução:** ao reexecutar o pipeline sobre entrada sem alteração de payload, `_prompt_version` ou `_model_id`, o delta inédito deve ter `0` linhas, resultando em **`0` chamadas ao endpoint** e custo adicional exato de **`US$ 0,00`**.

---

## Alavanca 2 — *Pre-Flight Budget Gate* (Disjuntor Financeiro Pré-Voo em Modo *Fail-Closed*)

Antes de enviar **qualquer** requisição a `ai_query` ou endpoint de *Batch Inference*, execute o **Pre-Flight Budget Gate** determinístico sobre o delta inédito:

### Fórmulas Obrigatórias

- `novas_linhas = count(delta_inedito)`
- `tokens_entrada_estimados = SUM(CEIL(LENGTH(payload_normalizado) / chars_per_token_conservative) + prompt_template_tokens)`
  *(use `chars_per_token_conservative <= 3.5`, padrão `3.0` chars/token para PT-BR e JSON, mantendo margem conservadora)*
- `tokens_saida_maximos = novas_linhas * max_tokens`
- `custo_estimado_usd = (tokens_entrada_estimados / 1_000_000) * input_price_per_1m_tokens_usd + (tokens_saida_maximos / 1_000_000) * output_price_per_1m_tokens_usd`

### Regra de Decisão *Fail-Closed*

1. Verifique a validade de todos os parâmetros obrigatórios: `max_rows_per_run`, `max_batch_budget_usd`, `max_tokens`, `input_price_per_1m_tokens_usd` e `output_price_per_1m_tokens_usd`.
2. **Se qualquer parâmetro obrigatório estiver ausente, nulo, `NaN` ou `<= 0`:** aborte em modo **fail-closed** imediatamente com `0` chamadas ao modelo.
3. Valide cumulativamente:
   - `novas_linhas <= max_rows_per_run`
   - `custo_estimado_usd <= max_batch_budget_usd`
4. **Se qualquer limite for excedido:** aborte antes da inferência, registrando as métricas calculadas (`novas_linhas`, `tokens_entrada_estimados`, `tokens_saida_maximos`, `custo_estimado_usd` e tetos aprovados) sem emitir PII nos logs.

---

## Alavanca 3 — Contenção por Registro, Ambiente e Roteamento de Modelos

### 3.1 Contenção por Registro

- **Truncamento determinístico de entrada:** aplique teto explícito `max_input_chars` por coluna textual antes de compor `request` (ex.: `LEFT(col, max_input_chars)` em SQL ou `F.substring(F.col(c), 1, max_input_chars)` em PySpark).
- **Teto de saída constante:** fixe `max_tokens` como constante em `modelParameters => named_struct('max_tokens', <const>, 'temperature', 0.0)`.
- **Esquema plano e estrito (`responseFormat`):** exija JSON Schema plano (ou DDL `STRUCT`) com:
  - `"strict": true`
  - `"additionalProperties": false`
  - matriz `"required"` completa listando todas as propriedades
  - `"enum"` para classificações de domínio fechado.

### 3.2 Contenção por Ambiente

- **Ambiente `dev` e validação exploratória contra endpoint real:** exija contenção explícita com **`LIMIT N`** ou amostragem determinística por hash:
  ```sql
  WHERE MOD(ABS(HASH(pk)), 100) < 5
  LIMIT 500
  ```
- **CI e suítes automatizadas:** proibido disparar endpoints pagos; testes em CI utilizam exclusivamente **fakes determinísticos em memória a `US$ 0,00`** e `0` requisições de rede.

### 3.3 Roteamento de Modelos e Capacidade

- **Padrão de alto volume:** priorize funções nativas Databricks; quando usar `ai_query`, escolha modelos compactos gerenciados em `system.ai.*` com perfil *Batch Inference*.
- **Cascata frontier:** modelos pesados/frontier entram apenas em subconjuntos filtrados (ex.: registros ambíguos de baixa confiança) ou mediante justificativa explícita de custo-benefício.
- **Transição *Pay-Per-Token* -> *Provisioned Throughput*:**
  - *Pay-Per-Token* está sujeito a limites de taxa (`ITPM`, `OTPM`, `RPM`, `RPS`) e respostas transitórias HTTP `429` / `503`.
  - Promova para *Provisioned Throughput* somente após medir a carga em amostra canário e comprovar que o volume recorrente ou a taxa de `429` / `503` excede o envelope *Pay-Per-Token* para o SLA exigido, conferindo o gasto em `system.billing.usage`.

---

## Alavanca 4 — Conservação de Registros, Quarentena Segura e *Circuit Breaker*

### 4.1 Invariante Matemática de Conservação

Antes da etapa `Publish` do padrão WAP, verifique obrigatoriamente:

```text
count(entrada_delta) == count(validos_schema) + count(quarentena_ia)
```

Se a diferença absoluta for `>= 1` registro, **falhe o estágio e bloqueie o `Publish`**. Nenhum registro pode desaparecer silenciosamente entre entrada, validação e quarentena.

### 4.2 Política de Retentativas (Sem Loop Caro)

| Classe de Falha | Política de Retry | Ação |
| :--- | :--- | :--- |
| Erro de JSON Schema, tipo físico ou regra de domínio na saída | **0 retries** (0 retentativas automáticas) | Roteia imediatamente para `quarentena_ia` (evita queimar tokens repetindo erro determinístico de prompt/schema). |
| Erro transitório de endpoint (HTTP **`429`**, **`503`** ou timeout de rede) | Teto máximo **<= 3 retries** (<= 3 retentativas) com **backoff exponencial** + jitter | Reprocessa apenas o subconjunto transitório; esgotado o teto de 3 retentativas, roteia para `quarentena_ia`. |

### 4.3 Quarentena Segura e Conformidade LGPD (`quarentena_ia`)

- **Colunas mínimas de `quarentena_ia`:** chave de negócio (`pk`), `_input_hash`, `_prompt_version`, `_model_id`, `error_category`, `error_message` (ou código de violação de contrato), `_quarantined_at` (UTC) e `_batch_id`.
- **Governança de acesso e retenção:** `quarentena_ia` **herda obrigatoriamente as mesmas ACLs do Unity Catalog**, criptografia e janela de retenção/descarte **LGPD** da tabela de origem.
- **Zero PII em logs:** nunca emita payloads brutos, textos de usuário, CPF, nome, e-mail ou telefone nos logs de execução do driver/executor.

### 4.4 *Circuit Breaker* em Amostra Canário

Quando `novas_linhas > canary_threshold_rows`:

1. Execute primeiro uma amostra canário determinística (ex.: por hash da chave primária).
2. Calcule `taxa_quarentena = count(quarentena_canario) / count(amostra_canario)`.
3. Se `taxa_quarentena > max_quarantine_rate` (padrão configurável **`0.05`**, ou **`5%`**), ative o **circuit breaker** e aborte a execução imediatamente antes de submeter o restante do lote, preservando o orçamento aprovado.

---

## Segurança para IA e Dados (`OWASP LLM01`, `LLM02`, `LLM05`, `LLM10`, `ASI02`)

| Código | Risco | Controle Obrigatório |
| :--- | :--- | :--- |
| **`LLM01`** | Injeção de prompt via registros de negócio | Trate todo conteúdo de linha como dado não confiável. Separe instrução fixa versionada do dado com **delimitadores explícitos** (ex.: `<DADOS_NAO_CONFIAVEIS>...</DADOS_NAO_CONFIAVEIS>`) e proíba instruções dinâmicas originadas de colunas. |
| **`LLM02`** | Exposição de PII e credenciais | Projete apenas colunas mínimas; aplique `ai_mask` (ou tokenização determinística) antes de cruzar fronteira de modelo externo; use **`dbutils.secrets`**, **OIDC** ou Unity Catalog Connections (**`0` credenciais literais**); mantenha `0` PII real em logs, prompts de exemplo e fixtures. |
| **`LLM05`** | Uso inseguro de saída do modelo | Valide toda saída contra schema tipado e regras de domínio antes de persistir. É **proibido interpolar** saída do modelo em **SQL dinâmico**, comandos de shell, **`eval`**, **`exec`** ou caminhos de arquivo. |
| **`LLM10`** | Consumo ilimitado / *Denial-of-Wallet* | Aplique idempotência SHA-256, *Pre-Flight Budget Gate* fail-closed, `max_input_chars`, `max_tokens`, `LIMIT` em `dev`, teto `<= 3` retries em `429`/`503` e *circuit breaker* de `5%`. |
| **`ASI02`** | Uso indevido de ferramentas / excesso de agência | Núcleo puro sem chamadas externas; saída de `ai_query` nunca dispara ferramentas ou mutações fora do estágio; WAP com conservação bloqueia publicações parciais ou corrompidas. |

---

## Contrato do Sensor Estático `scripts/harness/check_ai_query_guard.py`

O repositório dispõe do sensor estático `stdlib-only` em `scripts/harness/check_ai_query_guard.py` para inspecionar arquivos `.sql` e `.py` (ignorando comentários, docstrings, literais inertes e diretórios de documentação/testes).

### Regras Verificadas

1. **`missing-fail-on-error`:** toda chamada `ai_query(...)` deve declarar `failOnError => false` (SQL) ou `failOnError=False` / `fail_on_error=False` (Python).
2. **`missing-output-control`:** toda chamada `ai_query(...)` deve declarar `responseFormat` **ou** `max_tokens` em `modelParameters`.
3. **`missing-incremental-guard`:** o statement SQL ou escopo PySpark envolvente deve conter proteção incremental/contenção explícita (`LEFT ANTI JOIN`, `MERGE INTO`, `LIMIT`, `TABLESAMPLE`, `NOT EXISTS`, `.limit(`, `.sample(`, `left_anti` ou filtro `WHERE` incremental).

### Supressão Auditável (`ai-query-guard: allow`)

Quando uma chamada excepcional justificada em ADR/revisão não puder atender a uma das heurísticas estáticas (por exemplo, filtro incremental aplicado em view anterior auditada), adicione comentário explícito na mesma linha ou na linha imediatamente anterior com o marcador:

```sql
-- ai-query-guard: allow (delta ja filtrado em view upstream auditada)
```

ou em Python:

```python
# ai-query-guard: allow (contencao aplicada na etapa anterior do job)
```
