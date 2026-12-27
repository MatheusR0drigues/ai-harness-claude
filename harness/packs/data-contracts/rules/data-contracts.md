---
paths:
  - "**/*odcs*.yaml"
  - "**/*odcs*.yml"
  - "**/datacontract*.yaml"
  - "**/datacontract*.yml"
  - "contracts/**/*.yaml"
  - "contracts/**/*.yml"
  - "schemas/**/*.yaml"
  - "schemas/**/*.yml"
---

# Contratos de Dados (ODCS v3.2.0) e Prevenção de Schema Drift

Regras específicas do projeto para definição, evolução e validação de contratos de dados declarativos entre produtores e consumidores, verificadas pelo gate offline `data-contracts-sanity`.

## Contratos ODCS `3.2.0`, Híbridos e Evolução SemVer

- Todo manifesto ODCS YAML exposto entre domínios deve declarar identidade (`id`), `apiVersion` (`v3.2.0`), `kind: DataContract`, versão SemVer (`MAJOR.MINOR.PATCH`), domínio proprietário, classificação LGPD/PII, esquema físico tipado com nulabilidade explícita e SLAs de frescor, completude e unicidade.
- Utilize os recursos semânticos de ODCS `3.2.0`: bloco `context` de domínio, `semanticType` e `transformLogic` por coluna, lista `synonyms` para descoberta em ontologias/BI, tipo lógico `vector` para embeddings, marcação `deprecated` para descontinuação controlada e parametrização `${VAR:-default}` sem segredos literais.
- Respeite a compatibilidade SemVer: use `PATCH` para ajustes documentais, `MINOR` apenas para adição de coluna opcional (`nullable: true`) e `MAJOR` com janela *expand-contract* para remoções, renomeações ou mudanças incompatíveis de tipo/chave.
- Em contratos híbridos sob `contracts/` (Markdown/YAML/JSON de ontologia ou camada semântica), mantenha referências cruzadas locais válidas dentro da raiz do repositório e acompanhe com sidecar `.sha256` (LF) atualizado; especificações **OpenAPI** (`openapi:` / `swagger:`) são excluídas da checagem ODCS para coexistência sem falsos positivos.
- Valide alterações localmente com `data-contracts-sanity` e em CI com `datacontract lint` e `datacontract breaking` antes de publicar nova versão.
- Nunca inclua amostras reais com PII nos exemplos do contrato; use apenas dados sintéticos.

## Fronteira Estrita e Linhagem Consumidora

- Rejeite `inferSchema=True` e `SELECT *` em fronteiras de produção, camadas Gold e views consumidas por BI; valide explicitamente com `StructType`, Pandera ou Pydantic v2.
- Desvie payloads ou lotes com *schema drift* inesperado para quarentena sem vazar valores pessoais nos logs (registre apenas nomes de colunas e tipos divergentes).
- Antes de renomear ou alterar colunas expostas, rastreie a linhagem consumidora em SQL, Metric Views, Unity Ontology, modelos `.tmdl`, expressões M e visuais PBIR.

## Skills Relacionadas

- Carregue `data-contracts-odcs` ao redigir, versionar ou validar manifestos ODCS `3.2.0` YAML e fluxos `data-contracts-sanity` / `datacontract lint`/`breaking`.
- Carregue `schema-drift-gatekeeper` ao projetar validação estrita em fronteiras, evolução controlada de esquema e análise de impacto em SQL ou BI/PBIP.
