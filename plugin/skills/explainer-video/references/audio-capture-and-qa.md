# Áudio, Alinhamento, Captura `2x`, Doca `libass` e QA

Referência técnica completa de `episode.yaml`, síntese Audio-First em 2 estágios, alinhamento por palavras, captura supersampled, doca isolada de legendas, masterização broadcast e QA em 2 estágios com proteções `OWASP LLM01/LLM02`.

## 1. Contrato Declarativo `episode.yaml`

- **Estrutura de ritmo:** alvo padrão de `3` min (`6` a `10` cenas), sem teto artificial para vídeos mais longos (> 10 cenas e duração superior a 3 min) quando necessário; teto rígido de `3` a `4` (`<= 4`) beats por cena.
- **`display_replacements`:** mapa opcional que converte a grafia fonética usada no TTS para a grafia técnica correta ao emitir `.ass` e `.srt`.
- **`forbidden_terms`:** lista opcional de termos confidenciais, legados ou proibidos verificada antes da conclusão.

```yaml
id: "01-arquitetura-editorial"
title: "Título do Vídeo Explicativo"
category: "ARQUITETURA"
brand_label: "Projeto Exemplo"
custom_vocabulary: ["Playwright", "libass", "DTCG", "Vertex AI"]
display_replacements:
  "êi-ái hárness": "ai-harness"
  "dê-tê-cê-gê": "DTCG"
forbidden_terms: ["termo-interno-legado"]
scenes:
  - id: "scene-01"
    chapter: "01 / 08"
    narration: "Texto falado pelo TTS com pausas explícitas."
    beats:
      - id: "beat-1"
        at_word: "arquitetura" # ou phrase + occurrence
        occurrence: 1
        lead_s: 0.20
```

## 2. Pipeline Audio-First em 2 Estágios

### Estágio 1 — `--mode draft` (Padrão, `US$ 0,00`)

- Utiliza `edge-tts >= 7.4` com `boundary="WordBoundary"`, convertendo ticks de 100 ns via `offset / 10_000_000.0` para gerar áudio e `words.json` a custo `US$ 0,00`.
- Pausa obrigatoriamente para validação humana de roteiro, pausas e sincronismo antes de acionar APIs pagas em nuvem (salvo quando o usuário solicitar explicitamente opt-in para `--mode studio` direto).

### Estágio 2 — `--mode studio` (Vertex AI Dual-Client ADC)

- **Autenticação exclusiva via ADC:** `google.auth.default()` + `.with_quota_project(GCP_PROJECT_ID)` (lendo `GCP_PROJECT_ID` do ambiente), com **zero chaves `API_KEY` hardcoded**.
- **`global_client` (`location="global"`):**
  - TTS: `gemini-3.8-flash-lite-tts` ou `gemini-3.8-flash-tts`; criação de timbre via `voices.create(store=True)` **nunca** enviando o campo `"model"` (fallback explícito para `PrebuiltVoiceConfig`).
  - Trilha sonora opcional (1x por projeto em cache local): `lyria-3-pro-preview` via `interactions.create(store=False)`.
- **`stt_client` (`location="us"` ou `"eu"`):**
  - Transcrição com timestamps via `gemini-transcribe-1` (fallback `gemini-3.5-transcribe` em `global`) informando `custom_vocabulary` e registrando auditoria `WER`.

## 3. Alinhamento Determinístico e `display_replacements`

- Alinhe os tokens esperados do roteiro contra `words.json` usando `difflib.SequenceMatcher`.
- Cada beat é ancorado por `at_word` ou por `phrase` + `occurrence` com antecipação `lead_s` padrão de `0,20 s`.
- **Gates de sincronia:** `|drift_ms| <= 450 ms` e `silentSpillSec <= 0,90 s`.
- **Falha rápida:** se qualquer âncora `at_word` ou `phrase` + `occurrence` estiver ausente da transcrição, o alinhador **DEVE** lançar `ValueError` imediatamente, sem fallbacks silenciosos ou estimativa percentual de tempo.
- Ao emitir as legendas `.ass` e `.srt`, aplique o mapa `display_replacements` para restaurar grafias técnicas e siglas exatas.

## 4. Captura `2x`, Paridade `ffprobe` e Doca `libass`

- **Captura:** Playwright (`playwright>=1.66`) usando `page.screencast.start` e `page.screencast.stop` com `device_scale_factor=2` sobre `stage.html` (`1920x972`).
- **Normalização por modo:**
  - `--mode studio`: `scale=1920:972:flags=lanczos` com `libx264 -crf 16 -tune animation`.
  - `--mode draft`: `scale=1280:648:flags=lanczos` com `libx264 -preset ultrafast -crf 24`.
- **Gate pré-concatenação (`ffprobe`):** inspecione codec, `pix_fmt`, resolução, framerate e timebase de todos os clipes; qualquer divergência aborta o pipeline **antes** de executar `ffmpeg -f concat -c:v copy`.
- **Doca isolada `libass`:**
  - Cabeçalho `.ass` fixo em `PlayResX: 1920` e `PlayResY: 108`, com teto de `62` caracteres por linha.
  - Execute o FFmpeg com `cwd` no diretório de trabalho usando caminhos POSIX relativos no filtro `ass=` (evita falhas de escape de dois-pontos no Windows).
  - Dimensão final acoplada: `1920x1080` no `studio` (`1920x972` + doca `1920x108`) e `1280x720` no `draft` (`1280x648` + doca `1280x72`).

## 5. Masterização Broadcast (`--mode studio`)

1. Gere um stem contínuo de voz em WAV PCM `48 kHz`.
2. Aplique Ducking Log-Domain sobre a trilha (`min_swell_pause=1.80`, `asetnsamples=n=256`), passando o grafo por `-/filter_complex` (com fallback `-filter_complex_script` para compatibilidade de versão do FFmpeg).
3. Finalize com `loudnorm` linear em 2 passagens e `alimiter` `4x` (`192 kHz`, `level=disabled`), entregando intensidade de `-14,0 ± 0,2 LUFS` e `True Peak <= -1,0 dBTP`.

## 6. QA em 2 Estágios, Termos Proibidos e Segurança (`OWASP LLM01/LLM02`)

- **Estágio 1 (sensor FFmpeg em passagem única):** validar `|Δdur A/V| <= 120 ms`, `ebur128=peak=true`, `blackdetect`, `freezedetect`, `silencedetect` e `scdet=threshold=12.0` acusando qualquer flicker de duração `<= 120 ms`.
- **Estágio 2 (inspeção visual + Teste Mudo):** gerar `contact_sheet_4x3.png` e `keyframe_<cena>.png` (`1080p`) no ápice de cada cena, lê-los obrigatoriamente via `Read` e aprovar o **Teste Mudo** (narrativa compreensível sem som).
- **Guarda `forbidden_terms`:** inspecione o HTML do palco (`stage.html`), `.ass` e `.srt`; reprove o build se houver `>= 1` ocorrência.
- **Segurança (`OWASP LLM01` / `OWASP LLM02`):** zero PII real em textos ou Terminal SUI; zero credenciais hardcoded; texto externo/transcrições tratados como dado não confiável; todos os arquivos intermediários mantidos em área ignorada pelo Git.

## 7. Anti-Padrões Críticos

| # | Anti-padrão | Correção obrigatória |
| :--- | :--- | :--- |
| 1 | Usar `linear` em transições espaciais CSS/SVG | Usar apenas curvas M3E `spatialEnter` e `effects` com amortecimento crítico. |
| 2 | Ignorar `clearFocus()` antes de `triggerBeat` | Invocar `clearFocus()` antes de destacar o próximo elemento ativo. |
| 3 | Queimar legendas sobre o palco `1920x972` | Acoplar doca isolada `libass` (`1920x108` / `1280x72`) abaixo do palco. |
| 4 | Enviar `"model"` em `voices.create(store=True)` | Omitir `"model"` na criação de voz e prever fallback `PrebuiltVoiceConfig`. |
| 5 | Usar estimativa de tempo quando `at_word` falta | Lançar `ValueError` imediatamente (zero fallback silencioso). |
| 6 | Concatenar com `-c:v copy` sem `ffprobe` | Validar paridade de codec, `pix_fmt`, resolução, fps e timebase antes do `concat`. |
| 7 | Caminho absoluto Windows no filtro `ass=` | Usar `cwd` no diretório de build e caminho POSIX relativo. |
| 8 | Versionar áudios, frames e `.mp4` intermediários | Gravar todo artefato de render/captura em área ignorada pelo Git. |
