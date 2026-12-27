# Dimensão A: Arquitetura Operável por Agentes e Troféu de Testes de Dados

Referência normativa da **Dimensão A (*Agent-Operable Data Pipelines*)** para projetar pipelines de dados em PySpark/SQL legíveis, modificáveis e verificáveis por agentes de engenharia com segurança, determinismo e custo zero de execução local.

## 1. Separação *Functional Core / Imperative Shell*

Todo estágio de pipeline AI-First deve isolar a lógica de negócio da infraestrutura de I/O e das chamadas de rede:

- **Núcleo Funcional (*Functional Core*):**
  - Composto exclusivamente por funções puras e determinísticas que recebem e retornam estruturas tipadas (`DataFrame`, `StructType`, objetos Pydantic v2 imutáveis).
  - Restrições absolutas: **`0` chamadas diretas de rede**, **`0` chamadas diretas a endpoints LLM** e **`0` leituras implícitas de catálogo remoto** (sem `spark.table(...)`, sem `spark.read...`, sem HTTP/SDK dentro do núcleo).
  - Toda normalização textual, cálculo de chaves de idempotência, truncamento (`max_input_chars`), montagem de prompts com delimitadores, cálculo de orçamento pré-voo, validação de esquema de resposta e reconciliação de contagens vivem no núcleo funcional.
- **Casca Imperativa (*Imperative Shell*):**
  - Orquestra exclusivamente leitura e escrita de tabelas Delta no Unity Catalog, execução do *Pre-Flight Budget Gate*, invocação única de `ai_query` / *Batch Inference* sobre o delta inédito, gravação em staging/quarentena, auditoria WAP e `Publish` atômico.
  - Injeta dependências externas (sessão Spark, configurações de orçamento, tabela de tarifas, fakes determinísticos em testes) pelas fronteiras.

## 2. Contratos Explícitos Tipados nas Fronteiras

Toda fronteira entre estágios (Bronze, Silver, Gold, Staging e Quarentena) exige contrato tipado explícito:

- **PySpark / Delta:** declarar `StructType` explícito em leituras, transformações estruturadas e contratos de saída (`responseFormat` ou `schema`).
- **Python / Config / Validação:** usar **Pydantic v2** para modelos de parâmetros, orçamento e parsing de payloads JSON; usar **Pandera** para asserções tabulares em DataFrames locais; usar **JSON Schema** ou **ODCS** (*Open Data Contract Standard*) para contratos de intercâmbio entre domínios.
- **Proibições expressas em estágios produtivos:**
  - É **proibido usar `inferSchema=True`** em qualquer leitor produtivo (CSV, JSON, Parquet ou APIs): esquemas inferidos em tempo de execução quebram contratos silenciosamente e impedem verificação estática por agentes.
  - É **proibido usar `SELECT *`** em estágios produtivos (especialmente antes de estágios com `ai_query`): faça projeção explícita das colunas necessárias para minimizar superfície de PII, evitar vazamento de colunas novas e manter determinismo de esquema.

## 3. Troféu de Testes de Dados em 4 Camadas

A verificação de pipelines operáveis por agentes segue obrigatoriamente o **Troféu de Testes de Dados em 4 camadas** ordenadas da mais barata/rápida para a mais próxima da produção:

| Camada | Escopo e Ferramentas | Custo / Rede / PII | Critério de Bloqueio |
| :--- | :--- | :--- | :--- |
| **1. Análise Estática e AST** | `ruff`, `pyright` (strict), checagem de antipadrões Spark e sensor estático `check_ai_query_guard.py`. | `US$ 0,00` / `0` rede / `0` PII | Bloqueia uso de `inferSchema=True`, `SELECT *`, `ai_query` sem guarda, interpolação insegura e violações de tipo. |
| **2. Testes Unitários e *Property-Based* em Memória** | `pytest` + `SparkSession` local (`assertDataFrameEqual`) ou motor em memória + Hypothesis (*property-based*) com DataFrames sintéticos e fakes determinísticos de LLM. | **`US$ 0,00`**, `0` chamadas externas, `0` dados reais com PII | Valida núcleo puro, idempotência (`0` linhas em reexecução), *Pre-Flight Budget Gate* fail-closed, conservação e roteamento para quarentena. |
| **3. Testes de Contrato de Esquema e Compatibilidade** | Validação de `StructType`, Pydantic v2, Pandera e JSON Schema / ODCS contra amostras sintéticas e evolução de versão (`backward compatibility`). | `US$ 0,00` / `0` rede / `0` PII | Bloqueia quebra silenciosa de campos `required`, mudança incompatível de tipos ou valores fora de `enum`. |
| **4. *Data Diff* em Clone Isolado** | Execução controlada em **clone isolado** (`SHALLOW CLONE` / `DEEP CLONE` no Unity Catalog de `dev`/`staging`) comparando distribuição, nulos, cardinalidade e taxa de quarentena antes da publicação. | Orçamento limitado (`LIMIT` / amostragem determinística em `dev`) / zero alteração em produção | Bloqueia `Publish` se houver divergência de conservação, schema drift inesperado ou taxa de quarentena acima do limiar. |

## 4. Exemplo de Referência: Core/Shell em PySpark + Teste em Memória

### 4.1 Núcleo Funcional Puro (`core.py`)

```python
from __future__ import annotations

from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

INPUT_SCHEMA = StructType(
    [
        StructField("ticket_id", StringType(), nullable=False),
        StructField("assunto_normalizado", StringType(), nullable=False),
    ]
)


def prepare_ai_candidates(
    source_df: DataFrame,
    *,
    prompt_version: str,
    model_id: str,
    max_input_chars: int,
) -> DataFrame:
    """Núcleo puro: projeta colunas mínimas, trunca texto e gera chave criptográfica."""
    if max_input_chars <= 0:
        raise ValueError("max_input_chars must be > 0")

    trimmed = F.substring(
        F.trim(F.coalesce(F.col("assunto_normalizado"), F.lit(""))), 1, max_input_chars
    )
    canonical_payload = F.to_json(F.struct(trimmed.alias("assunto")))

    return source_df.select(
        F.col("ticket_id"),
        trimmed.alias("assunto_truncado"),
        F.sha2(canonical_payload, 256).alias("_input_hash"),
        F.lit(prompt_version).alias("_prompt_version"),
        F.lit(model_id).alias("_model_id"),
    )
```

### 4.2 Casca Imperativa (`shell.py`)

```python
def run_pipeline_shell(spark, source_table: str, target_table: str, *, cfg) -> None:
    """Casca imperativa: lê projeção explícita, calcula delta e aplica WAP."""
    source_df = spark.table(source_table).select("ticket_id", "assunto_normalizado")
    candidates = prepare_ai_candidates(
        source_df,
        prompt_version=cfg.prompt_version,
        model_id=cfg.model_id,
        max_input_chars=cfg.max_input_chars,
    )
    existing_keys = spark.table(target_table).select(
        "ticket_id", "_input_hash", "_prompt_version", "_model_id"
    )
    delta_df = candidates.join(
        existing_keys,
        on=["ticket_id", "_input_hash", "_prompt_version", "_model_id"],
        how="left_anti",
    )
    # Em seguida: executar Pre-Flight Budget Gate fail-closed e WAP antes de publicar.
```

### 4.3 Teste Unitário em Memória (Camada 2, `US$ 0,00`)

```python
from pyspark.testing import assertDataFrameEqual


def test_prepare_ai_candidates_truncates_and_hashes(spark) -> None:
    rows = [("T-001", "  Solicitação sintética de acesso  ")]
    input_df = spark.createDataFrame(rows, schema=INPUT_SCHEMA)

    actual = prepare_ai_candidates(
        input_df,
        prompt_version="v1.0.0",
        model_id="system.ai.compact_model",
        max_input_chars=11,
    )

    assert actual.columns == [
        "ticket_id",
        "assunto_truncado",
        "_input_hash",
        "_prompt_version",
        "_model_id",
    ]
    row = actual.collect()[0]
    assert row["assunto_truncado"] == "Solicitação"
    assert len(row["_input_hash"]) == 64

    # Verifica determinismo comparando contra saída esperada construída com StructType explícito.
    expected = prepare_ai_candidates(
        spark.createDataFrame(rows, schema=INPUT_SCHEMA),
        prompt_version="v1.0.0",
        model_id="system.ai.compact_model",
        max_input_chars=11,
    )
    assertDataFrameEqual(actual, expected)
```
