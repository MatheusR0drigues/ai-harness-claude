---
name: data-contracts-odcs
description: "Definição e validação de Contratos de Dados ODCS v3.2.0 (YAML) com esquemas tipados, semântica (context, semanticType, synonyms, vector, deprecated), DQX v0.18, Metric Views, Unity Ontology, SemVer e gate data-contracts-sanity."
---

# Contratos de Dados (ODCS — Open Data Contract Standard v3.2.0)

Padroniza a fronteira formal entre produtores de dados (pipelines/aplicações) e consumidores (Gold, ML, Metric Views, ontologias de IA e painéis BI/PBIP) por meio de contratos versionados como código.

## Estrutura Essencial de um Contrato ODCS `3.2.0` (YAML)

Todo dataset exposto entre domínios deve manter um manifesto versionado (`apiVersion: v3.2.0`, MIME `application/odcs+yaml;version=3.2.0`, com validação de JSON Schema pinada na tag imutável `v3.2.0`) contendo:

1. **Identidade, Propriedade e Contexto:** `id`, `kind: DataContract`, `version` (SemVer `MAJOR.MINOR.PATCH`), domínio proprietário, classificação de sensibilidade (LGPD/PII) e bloco `context` (`RFC-0038`) com domínio e contexto de negócio estruturado.
2. **Esquema Estrutural e Tipos `3.2.0`:** nome de colunas, tipos físicos/lógicos exatos (incluindo `logicalType: vector` pela `RFC-0042` para embeddings), nulabilidade (`required`/`nullable`), chaves primárias/únicas e ciclo de vida `deprecated` (`RFC-0051`).
3. **Semântica de Negócio e Ontologia:** `semanticType` e `transformLogic` (`RFC-0034`), lista `synonyms` (`RFC-0041`) para descoberta semântica, unidade monetária/temporal e fuso horário padrão.
4. **Parametrização Segura e SLAs:** interpolação com fallback `${VAR:-default}` (`RFC-0050`, proibindo segredos literais) e SLAs de:
   - **Frescor (*Freshness*):** atraso máximo aceitável desde o evento ou última atualização bem-sucedida.
   - **Completude (*Completeness*):** percentual máximo tolerado de valores ausentes e invariante de não-vazio por partição esperada.
   - **Unicidade e Integridade:** ausência de duplicatas na chave de negócio e integridade referencial com dimensões críticas.

## Evolução Segura (SemVer) e Consumo Semântico

- **`PATCH`:** ajuste documental de descrição sem alterar dados ou validação.
- **`MINOR`:** adição de coluna **opcional** (`nullable: true`) ou relaxamento compatível sem quebrar consumidores existentes.
- **`MAJOR`:** remoção/renomeação de coluna, estreitamento de tipo, mudança semântica de cálculo ou alteração de chave primária. Exige janela *expand-contract*, marcação prévia com `deprecated` e aviso aos consumidores registrados.
- **Alinhamento Databricks (2026):** mantenha o contrato ODCS sincronizado com regras *read-only* do **DQX** v0.18, definições YAML 1.1 de **Metric Views** e termos modelados da **Unity Ontology**.

## Fluxo Automatizado em CI e Gate Local

- Execute o gate estático offline **`data-contracts-sanity`** (valida `apiVersion`, `kind`, `id`, SemVer `version`, bloco `schema` e integridade de sidecars `.sha256` em contratos híbridos sob `contracts/`), além de `datacontract lint` localmente e em PR.
- Compare a versão proposta contra a versão publicada em produção (`datacontract breaking`) para bloquear mudanças incompatíveis sem bump `MAJOR` e aprovação explícita dos consumidores impactados.
- Nunca inclua amostras reais com PII dentro dos exemplos do arquivo de contrato; use exclusivamente valores sintéticos.
