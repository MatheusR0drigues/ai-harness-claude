# Dimensão B: Estágios de IA/LLM em Lakehouse Databricks (`ai_query`, Funções Nativas e WAP)

Referência normativa da **Dimensão B** para estágios de inferência de IA/LLM em lote no Databricks Lakehouse, ancorada na documentação oficial em `docs.databricks.com`.

## 1. Matriz de Decisão: Funções Nativas Especializadas vs. `ai_query`

Antes de escrever prompts customizados em `ai_query`, verifique se a tarefa corresponde a uma função SQL nativa especializada de IA do Databricks (`docs.databricks.com`), pois elas reduzem complexidade de prompt, variabilidade de schema e custo operacional:

| Tarefa NLP / Documento | Função Nativa Prioritária | Quando Recorrer a `ai_query` |
| :--- | :--- | :--- |
| Mascarar entidades sensíveis / PII antes de persistir ou enviar a modelos externos | `ai_mask` | Apenas se houver regra de mascaramento customizada fora das entidades suportadas. |
| Classificar texto em categorias fechadas | `ai_classify` | Quando precisar de justificativa estruturada multi-campo junto da classe ou taxonomia dinâmica. |
| Extrair entidades específicas de texto livre | `ai_extract` | Quando o esquema de extração exigir objetos aninhados ou JSON Schema estrito customizado. |
| Resumir documentos ou interações | `ai_summarize` | Quando houver restrição de formato estruturado (`responseFormat`) ou estilo específico. |
| Traduzir textos entre idiomas | `ai_translate` | Apenas para glossário/domínio altamente especializado. |
| Extrair conteúdo e layout de PDFs/imagens/documentos | `ai_parse_document` | Para pós-processamento semântico sobre o texto já extraído. |
| Analisar sentimento (`positive`, `negative`, `neutral`, `mixed`) | `ai_sentiment` | Quando precisar de atribuição de sentimento por aspecto em JSON estruturado. |
| Enriquecimento composto, raciocínio controlado ou endpoint customizado | — | **`ai_query`** com *Mosaic AI Batch Inference* / Model Serving. |

**Regra normativa:** sempre que uma das 7 funções nativas (`ai_mask`, `ai_classify`, `ai_extract`, `ai_summarize`, `ai_translate`, `ai_parse_document`, `ai_sentiment`) atender diretamente à necessidade, priorize a função nativa em vez de `ai_query`.

## 2. Sintaxe Oficial de `ai_query` (`docs.databricks.com`)

Em cargas SQL ou PySpark em lote (`DBR >= 15.3` para `modelParameters`; `DBR >= 15.4 LTS` para `responseFormat`), utilize argumentos nomeados (`=>`) para explicitar contrato, resiliência e limites:

- `endpoint`: nome do endpoint de *Foundation Model API* (`system.ai.*`) ou endpoint provisionado no Model Serving.
- `request`: string de entrada composta com separação clara entre instrução fixa e dado delimitado/truncado.
- `returnType` (opcional quando `responseFormat` já define esquema ou saída padrão): tipo SQL explícito esperado.
- `failOnError => false`: **obrigatório em todo estágio em lote**. Retorna `STRUCT<response, errorMessage>` por linha e impede que uma falha pontual de endpoint ou filtro de conteúdo aborte o job inteiro.
- `modelParameters => named_struct('max_tokens', <int>, 'temperature', 0.0)`: aceita apenas valores **constantes por consulta** (`DBR >= 15.3`).
- `responseFormat`: suportado a partir do `DBR >= 15.4 LTS` com definição DDL `STRUCT<...>` ou JSON Schema estrito (`"strict": true`) para garantir saída tipada e determinística.

### 2.1 Exemplo Oficial em SQL (Incremental + Contenção + Desempacotamento)

```sql
WITH delta_inedito AS (
  SELECT
    src.ticket_id,
    LEFT(TRIM(src.assunto), 1200) AS assunto_truncado,
    SHA2(TO_JSON(NAMED_STRUCT('assunto', LEFT(TRIM(src.assunto), 1200))), 256) AS _input_hash
  FROM catalog_prod.silver.tickets_suporte AS src
  LEFT ANTI JOIN catalog_prod.silver.tickets_enriquecidos AS dst
    ON src.ticket_id = dst.ticket_id
   AND SHA2(TO_JSON(NAMED_STRUCT('assunto', LEFT(TRIM(src.assunto), 1200))), 256) = dst._input_hash
   AND dst._prompt_version = 'v1.2.0'
   AND dst._model_id = 'databricks-meta-llama-3-1-8b-instruct'
  LIMIT 50000
),
inferencia_bruta AS (
  SELECT
    ticket_id,
    _input_hash,
    ai_query(
      endpoint => 'databricks-meta-llama-3-1-8b-instruct',
      request => CONCAT(
        'Classifique o ticket abaixo em exatamente uma categoria permitida.\n',
        '<DADOS_NAO_CONFIAVEIS>\n',
        assunto_truncado,
        '\n</DADOS_NAO_CONFIAVEIS>'
      ),
      failOnError => false,
      modelParameters => named_struct('max_tokens', 128, 'temperature', 0.0),
      responseFormat => '{
        "type": "json_schema",
        "json_schema": {
          "name": "ticket_classification",
          "strict": true,
          "schema": {
            "type": "object",
            "properties": {
              "categoria": {"type": "string", "enum": ["faturamento", "acesso", "tecnico", "outros"]}
            },
            "required": ["categoria"],
            "additionalProperties": false
          }
        }
      }'
    ) AS ai_result
  FROM delta_inedito
)
SELECT
  ticket_id,
  _input_hash,
  'v1.2.0' AS _prompt_version,
  'databricks-meta-llama-3-1-8b-instruct' AS _model_id,
  CURRENT_TIMESTAMP() AS _processed_at,
  '${batch_id}' AS _batch_id,
  ai_result.response AS raw_response,
  ai_result.errorMessage AS error_message
FROM inferencia_bruta;
```

## 3. Desempacotamento Obrigatório de `(response, errorMessage)`

Quando `failOnError => false` está ativo, `ai_query` retorna um `STRUCT` com os campos `response` e `errorMessage`. Todo pipeline deve desempacotar explicitamente ambos os campos:

- **Rota válida (candidata à validação de schema):** `errorMessage IS NULL AND response IS NOT NULL`.
- **Rota de quarentena (`quarentena_ia`):** `errorMessage IS NOT NULL OR response IS NULL`.
- Nunca ignore `errorMessage`, nunca faça `COALESCE(ai_result.response, '')` descartando a falha e nunca aborte o estágio inteiro por um erro isolado de registro quando o *circuit breaker* estiver dentro da tolerância.

## 4. Proibição de *Micro-Batching* Manual em Python

- **É expressamente proibido fazer *micro-batching* manual em laços Python** (`for chunk in ...: spark.sql(...)` ou `collect()` + loop HTTP por registro/fatia) sobre o DataFrame.
- **Motivo técnico:** o motor Spark/Photon paraleliza e agenda automaticamente as chamadas de `ai_query` e *Mosaic AI Batch Inference* entre partições e executores com controle interno de concorrência. Laços Python serializam a execução no driver, desperdiçam cluster, dificultam checkpoints e quebram a atomicidade do lote.
- Submeta o delta incremental em **uma única consulta SQL/DataFrame paralelizável** (precedida, quando aplicável, apenas pela amostra canário de validação).

## 5. Linhagem Mínima Obrigatória (5 Colunas)

Toda tabela produzida por estágio de IA/LLM deve gravar exatamente as **5 colunas mínimas de linhagem** junto da chave de negócio:

| Coluna | Tipo | Semântica Obrigatória |
| :--- | :--- | :--- |
| `_input_hash` | `STRING` | `SHA-256` hexadecimal (`64` caracteres minúsculos) do payload normalizado enviado ao modelo. |
| `_prompt_version` | `STRING` | Identificador imutável da versão do template de prompt (ex.: `v1.2.0` ou digest do prompt). |
| `_model_id` | `STRING` | Identificador exato do modelo/endpoint versionado utilizado na inferência. |
| `_processed_at` | `TIMESTAMP` | Timestamp UTC da conclusão da inferência (`CURRENT_TIMESTAMP()` em Spark UTC). |
| `_batch_id` | `STRING` | Identificador único da execução / job run para rastreabilidade e auditoria. |

## 6. Publicação *Write-Audit-Publish (WAP)* e Rollback Delta

A promoção para a tabela consumida por aplicações ou camadas Silver/Gold segue o padrão **Write-Audit-Publish (WAP)** em 3 estágios:

1. **Write:** escreve o resultado da inferência em tabela ou partição de staging (ou versão intermediária isolada), separando `validos_schema` e `quarentena_ia`.
2. **Audit:** executa verificações determinísticas antes de publicar:
   - Conservação exata de registros (`count(entrada_delta) == count(validos_schema) + count(quarentena_ia)`).
   - Conformidade física e semântica com o contrato tipado (zero nulos proibidos, tipos e `enum` válidos).
   - Taxa de quarentena dentro do limite aceito.
   - Se qualquer auditoria falhar, **bloqueie o estágio `Publish`**.
3. **Publish:** promove os registros válidos de forma atômica (`MERGE INTO` ou transação Delta em tabela alvo).

### Procedimento de Rollback Transacional

Em caso de regressão de qualidade detectada após o `Publish`, execute rollback atômico pela tabela de histórico Delta (`DESCRIBE HISTORY <tabela>`):

```sql
-- Inspecionar versões anteriores e restaurar estado exato antes do Publish defeituoso
DESCRIBE HISTORY catalog_prod.silver.tickets_enriquecidos;
RESTORE TABLE catalog_prod.silver.tickets_enriquecidos TO VERSION AS OF 42;
```

## 7. Auditoria Contínua de Consumo (`system.billing.usage`)

Monitore o gasto real de endpoints *Pay-Per-Token*, *Provisioned Throughput* e *Batch Inference* diretamente nas tabelas de sistema do Unity Catalog (`system.billing.usage`):

```sql
SELECT
  usage_date,
  sku_name,
  billing_origin_product,
  usage_metadata.endpoint_name AS endpoint_name,
  SUM(usage_quantity) AS total_dbus
FROM system.billing.usage
WHERE usage_date >= DATE_SUB(CURRENT_DATE(), 30)
  AND billing_origin_product IN ('MODEL_SERVING', 'BATCH_INFERENCE')
GROUP BY usage_date, sku_name, billing_origin_product, usage_metadata.endpoint_name
ORDER BY usage_date DESC, total_dbus DESC;
```
