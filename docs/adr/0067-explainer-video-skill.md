# ADR-0067: Skill Standalone `explainer-video` para Vídeos Explicativos Editoriais 16:9

- Date: 2026-12-24
- Status: Accepted (complementa [ADR-0014](0014-tamper-detection-baseline.md), [ADR-0048](0048-release-craft-pack-and-product-video-skill.md) e [ADR-0049](0049-release-version-bump-gate.md))

## Context

A skill `product-video-tutorial` (`plugin/skills/product-video-tutorial/SKILL.md`, introduzida na [ADR-0048](0048-release-craft-pack-and-product-video-skill.md)) foi desenhada para gravar interfaces reais em navegador (`React`, `Streamlit`, `Power BI`) usando `probe` de DOM, cursor Fitts, spotlights e adapters por superfície.

Quando a demanda é produzir vídeos explicativos editoriais em `16:9` sobre conceitos técnicos, arquiteturas, frameworks, CLIs, plugins, bibliotecas, pipelines de dados, comparativos ou onboarding **sem UI viva gravável**, carregar instruções de automação de interface viva consome contexto sem benefício e aumenta o acoplamento com adapters de aplicação.

## Decision

1. **Nova skill `standalone` `explainer-video` (`100%` Markdown, `16:9` exclusivo):**
   - Criar `plugin/skills/explainer-video/SKILL.md` (`<= 120` linhas), `plugin/skills/explainer-video/references/editorial-stage-and-primitives.md` e `plugin/skills/explainer-video/references/audio-capture-and-qa.md`, com `0` arquivos `.py` internos conforme `scripts/harness/check_structure.py`.
   - Separar formalmente o escopo entre `explainer-video` (palco editorial único `1920x972`, física M3E sem `linear`, SVG animado, gráficos, Terminal SUI, tokens W3C DTCG `2025.10` compilados para CSS/BGR/FFmpeg, supersampling `2x` via Playwright, doca `libass` `1920x108` isolada e masterização `-14,0 LUFS`) e `product-video-tutorial` (UI real gravável), com roteamento cruzado bidirecional em ambos os `SKILL.md` e `composes_with` recíproco em `harness/catalog.toml`.

2. **Omissão de `detect_hints` amplos no catálogo (`harness/catalog.toml`):**
   - Registrar `[skills.explainer-video]` com `regime = "standalone"`, `min_profile = 2`, `external_requirements` declarativo (`ffmpeg`, `playwright>=1.66`, `edge-tts>=7.4`, `gcp-vertex-ai-adc (--mode studio)`) e **sem** `detect_hints`.
   - Vídeos explicativos editoriais não possuem marcador único de diretório em repositórios; hints genéricos causariam recomendações falsas em `scripts/harness/catalog.py` (`cli.py init --recommend`).

3. **Política Audio-First em 2 estágios (`--mode draft` padrão + opt-in `--mode studio`):**
   - Manter `--mode draft` (`edge-tts >= 7.4` a `US$ 0,00` e render `1280x720`) como estágio padrão com pausa para validação humana de roteiro e sincronia antes de gerar custos em nuvem (`OWASP LLM10`), permitindo opt-in direto para `--mode studio` (Vertex AI Dual-Client ADC via `GCP_PROJECT_ID`, sem credenciais hardcoded) quando solicitado explicitamente.

4. **Bump MINOR `0.22.0` (`50` skills, `16` `standalone`) e refresh humano de `harness/baseline.json`:**
   - Elevar o catálogo para **`50` skills** (`16` `standalone`, `24` `constellation`, `6` `core`, `3` `profile`, `1` `meta`), sincronizando `plugin/plugin.json`, `README.md`, `CONTRIBUTING.md`, `docs/CATALOG.md`, `tools/export_claude.py`, `tools/_claude_templates.py`, `CHANGELOG.md`, `pyproject.toml`, `uv.lock` e `scripts/harness/doctor.py` (`0.22.0`).
   - Em conformidade com a [ADR-0014](0014-tamper-detection-baseline.md) e o controle `ASI03`, a atualização de `harness/baseline.json` após a alteração de `scripts/harness/doctor.py` é executada exclusivamente pelo mantenedor humano via `scripts/harness/check_tamper.py --update`.

## Consequences

- `explainer-video` e `product-video-tutorial` mantêm fronteiras enxutas (`<= 120` linhas no roteador `SKILL.md`) e zero vazamento de marcas privadas ou termos de outros IDEs, preservando a exportação determinística em `tools/export_claude.py`.
- Repositórios comuns com documentação padrão não recebem recomendações espúrias de `explainer-video`, podendo ativá-la explicitamente via `--skills explainer-video`.
- O bump MINOR `0.22.0` e o refresh humano de `harness/baseline.json` preservam a integridade dos sensores (`scripts/harness/check_controls.py`).
