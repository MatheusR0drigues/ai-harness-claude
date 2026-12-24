# Palco Editorial, Física M3E, Primitivos Visuais e Tokens DTCG

Referência normativa de palco único HTML/CSS/SVG, animações Material 3 Expressive, vocabulário de primitivos sem gravação de interface viva e compilação de tokens W3C DTCG `2025.10`.

## 1. Contrato do Palco Editorial (`stage.html`)

- **Dimensões e geometria:** documento único `stage.html` em viewport lógica de `1920x972` px (composição final `1920x1080` com a doca `1920x108` no `studio`, ou `1280x648` + `1280x72` = `1280x720` no `draft`).
- **Superfície e cabeçalho:** fundo claro ou temático com grade de pontos (`dot-grid`) sutil e `topbar` persistente exibindo identidade configurável, tag de categoria e contador de capítulo no formato `NN / TT` (ex.: `01 / 08`).
- **API determinística global:**
  - `window.loadScene(sceneId)`: ativa a cena solicitada, atualiza o contador `NN / TT` na `topbar` e redefine todos os elementos para o estado inicial determinístico.
  - `window.triggerBeat(sceneId, beatId)`: chama obrigatoriamente `clearFocus()` antes de atribuir foco semântico (borda de destaque e elevação) ao elemento do beat ativo e disparar suas transições.

```js
window.clearFocus = function clearFocus() {
  document.querySelectorAll(".is-focused").forEach((el) => el.classList.remove("is-focused"));
};

window.triggerBeat = function triggerBeat(sceneId, beatId) {
  window.clearFocus();
  const target = document.querySelector(`[data-scene="${sceneId}"] [data-beat="${beatId}"]`);
  if (!target) {
    throw new Error(`Beat ausente no palco: ${sceneId}/${beatId}`);
  }
  target.classList.add("is-visible", "is-focused");
};
```

## 2. Física Material 3 Expressive (M3E)

- **`spatialEnter`:** entrada e reposicionamento espacial com desaceleração orgânica e amortecimento crítico (`cubic-bezier(0.16, 1.0, 0.3, 1.0)`), sem quique exagerado.
- **`effects`:** opacidade, cor, borda semântica e elevação com resposta rápida e amortecimento crítico (`cubic-bezier(0.0, 0.0, 0.2, 1.0)`).
- **Proibição de `linear`:** é terminantemente proibido usar a função de tempo `linear` em qualquer movimento espacial CSS ou SVG no palco; apenas `spatialEnter` e `effects` são permitidos para transições visuais.

## 3. Vocabulário de Primitivos Visuais (Zero UI Viva)

1. **Gráficos de barras e comparativos animados:**
   - Utilize barras `.bar-fill` e rótulos `.bar-label` com revelação progressiva via atraso escalonado (*stagger*) determinístico por beat (`4` a `6` itens, intervalo de `60–100 ms`).
   - Sempre ancore título interpretativo e rótulos diretos de valor sem depender de legenda externa distante.
2. **Diagramas de fluxo e malha fechada em SVG:**
   - Revele conectores e trilhas com `stroke-dashoffset` e setas sincronizadas aos beats da narração.
   - Aplique em todo SVG e ícone vetorial anti-serrilhado os atributos `shape-rendering="geometricPrecision"`, `vector-effect="non-scaling-stroke"` e `stroke-width` `>= 2,2 px` para nitidez em supersampling `2x`.
3. **Estruturas conceituais (teto estrito de `1` conceito principal por cartão):**
   - `Bento Grid`: grade modular de cartões equilibrados com elevação semântica no foco.
   - `comparativo lado a lado`: contraste direto Antes/Depois ou Abordagem A vs. B.
   - `camadas empilhadas`: pilha arquitetural com destaque progressivo por nível.
   - `pipeline sequencial`: estágios ordenados em fluxo horizontal com passagem de foco por `triggerBeat`.
4. **Terminal SUI, tese/equação e fechamento:**
   - `Terminal SUI`: representação escura e estilizada de comandos e saídas de CLI em HTML/CSS no palco editorial, sem gravação de terminal interativo vivo e com dados 100% sintéticos.
   - **Cartões de tese ou equação:** bloco tipográfico de alto impacto para sínteses, métricas centrais ou fórmulas.
   - **Cartão `lockup` de fechamento:** cartão final de síntese com identidade configurável do projeto e chamada técnica objetiva.

## 4. Sistema de Tokens W3C DTCG `2025.10` (`brand.tokens.json`)

- **Agnóstico de marca e substituível:** todo projeto define seu `brand.tokens.json` no padrão W3C DTCG `2025.10` sem acoplamento a marcas privadas; o preset editorial abaixo (`60-30-10`: `60%` superfície papel, `30%` estrutura marinho/tipografia, `10%` acento semântico) é 100% substituível.
- **Contraste obrigatório:** mínimo WCAG AA `>= 4,5:1` para texto no palco (`9,6:1` corpo, `11,1:1` título no preset) e `>= 7:1` (alvo `11:1` no preset) na doca de legendas.
- **Compilação de fonte única:** o compilador lê `brand.tokens.json` e gera simultaneamente:
  1. **variáveis CSS** (`#RRGGBB`) para `stage.html`;
  2. **cores `.ass` em ordem BGR** (`&H00BBGGRR`, invertendo R e B para evitar troca silenciosa entre vermelho e azul);
  3. **cores hexadecimais FFmpeg** (`0xRRGGBB`) para filtros `drawbox`/`color`/fundo da doca.

```json
{
  "$schema": "https://www.designtokens.org/schemas/2025.10/format.json",
  "color": {
    "canvas": {
      "paper": { "$type": "color", "$value": "#FAF8F5" },
      "surface": { "$type": "color", "$value": "#F3EFEA" },
      "elevated": { "$type": "color", "$value": "#FFFFFF" },
      "dock": { "$type": "color", "$value": "#1E3A5F" },
      "terminal": { "$type": "color", "$value": "#13263F" }
    },
    "ink": {
      "primary": { "$type": "color", "$value": "#1E3A5F" },
      "strong": { "$type": "color", "$value": "#1C1917" },
      "body": { "$type": "color", "$value": "#44403C" },
      "onDark": { "$type": "color", "$value": "#FAF8F5" }
    },
    "accent": {
      "primary": { "$type": "color", "$value": "#D97706" },
      "primaryInk": { "$type": "color", "$value": "#92400E" }
    },
    "semantic": {
      "passInk": { "$type": "color", "$value": "#0F5132" },
      "failInk": { "$type": "color", "$value": "#991B1B" },
      "agentInk": { "$type": "color", "$value": "#5B21B6" },
      "specInk": { "$type": "color", "$value": "#1E3A5F" }
    }
  },
  "motion": {
    "curve": {
      "spatialEnter": { "$type": "cubicBezier", "$value": [0.16, 1.0, 0.3, 1.0] },
      "effects": { "$type": "cubicBezier", "$value": [0.0, 0.0, 0.2, 1.0] }
    }
  }
}
```
