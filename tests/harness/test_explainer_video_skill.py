"""Testes de contrato, catálogo, segurança e integridade para a skill explainer-video."""

from __future__ import annotations

import re

import check_structure
import config

REPO_ROOT = config.REPO_ROOT
SKILL_DIR = REPO_ROOT / "plugin" / "skills" / "explainer-video"
SKILL_MD = SKILL_DIR / "SKILL.md"
STAGE_MD = SKILL_DIR / "references" / "editorial-stage-and-primitives.md"
AUDIO_MD = SKILL_DIR / "references" / "audio-capture-and-qa.md"
PRODUCT_VIDEO_SKILL_MD = REPO_ROOT / "plugin" / "skills" / "product-video-tutorial" / "SKILL.md"


def test_explainer_video_skill_layout_and_frontmatter() -> None:
    assert SKILL_MD.is_file(), "missing SKILL.md"
    assert STAGE_MD.is_file(), "missing references/editorial-stage-and-primitives.md"
    assert AUDIO_MD.is_file(), "missing references/audio-capture-and-qa.md"
    assert list(SKILL_DIR.rglob("*.py")) == []

    errors = check_structure.check_skill_folder(SKILL_DIR, REPO_ROOT)
    assert errors == []

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    assert len(skill_text.splitlines()) <= 120
    meta = check_structure.parse_front_matter(skill_text)
    assert meta is not None
    assert meta.get("name") == "explainer-video"
    description = meta.get("description", "")
    assert 30 <= len(description) <= 1024
    assert "./references/editorial-stage-and-primitives.md" in skill_text
    assert "./references/audio-capture-and-qa.md" in skill_text


def test_explainer_video_scope_excludes_live_ui_and_vertical_formats() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    stage_text = STAGE_MD.read_text(encoding="utf-8")
    audio_text = AUDIO_MD.read_text(encoding="utf-8")
    combined_lower = "\n".join((skill_text, stage_text, audio_text)).lower()

    for token in (
        "16:9",
        "conceitos",
        "arquiteturas",
        "frameworks",
        "clis",
        "plugins",
        "bibliotecas",
        "pipelines de dados",
        "comparativos",
        "onboarding",
        "product-video-tutorial",
    ):
        assert token in combined_lower, f"explainer-video docs missing `{token}`"

    assert re.search(
        r"sem grava[cç][aã]o de (?:ui|interface) viva", skill_text, flags=re.IGNORECASE
    ), "SKILL.md must exclude live UI recording"
    assert re.search(
        r"exclusivamente.*16:9|formato horizontal.*16:9", skill_text, flags=re.IGNORECASE
    ), "SKILL.md must restrict output to horizontal 16:9"

    excluded_modes_and_live_ui = (
        "9:16",
        "social cut",
        "hook teaser",
        "gif loop",
        "fitts",
        "spotlight_multi_rect",
        "nativeinputvaluesetter",
        "ststatuswidget",
        "visualrendered",
        "probe de dom",
        "validate -> probe",
    )
    for forbidden_scope_token in excluded_modes_and_live_ui:
        assert forbidden_scope_token not in combined_lower, (
            f"explainer-video must not offer/reference `{forbidden_scope_token}`"
        )


def test_explainer_video_pacing_and_cognitive_budget() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    audio_text = AUDIO_MD.read_text(encoding="utf-8")
    combined = f"{skill_text}\n{audio_text}"

    assert re.search(r"3`?\s*min", combined)
    assert re.search(r"`?6`?\s*[a–-]\s*`?10`?\s*cenas", combined)
    assert re.search(
        r"sem teto artificial.*(?:>\s*10\s*cenas|mais de\s*`?10`?\s*cenas|>\s*3\s*min)",
        combined,
        flags=re.IGNORECASE,
    )
    assert re.search(r"<=?\s*4`?\s*beats", combined, flags=re.IGNORECASE)
    assert re.search(r"3`?\s*[a–-]\s*`?4`?", combined)


def test_explainer_video_skill_is_brand_agnostic_and_clean() -> None:
    forbidden = (
        "sakura",
        "vitrine",
        "orcamentos",
        "devinato",
        "{{",
        "AIza",
        "sk-",
        "claude",
        ".gemini",
        "flash_lite",
        "helium",
        "neon",
        "orchestrator",
        "hydrogen",
        ".claude",
        ".kiro",
        ".codex",
        "send_message",
        ".claude/",
    )
    for path in (SKILL_MD, STAGE_MD, AUDIO_MD):
        content = path.read_text(encoding="utf-8")
        lowered = content.lower()
        for token in forbidden:
            assert token.lower() not in lowered, f"{path.name} leaked `{token}`"
        for line_no, line in enumerate(content.splitlines(), start=1):
            leaks = check_structure.find_line_leaks(line)
            assert leaks == [], f"{path.name}:{line_no} leaked {leaks}"


def test_editorial_stage_contract_and_m3e_physics() -> None:
    stage_text = STAGE_MD.read_text(encoding="utf-8")

    for token in (
        "stage.html",
        "1920x972",
        "dot-grid",
        "topbar",
        "NN / TT",
        "window.loadScene",
        "window.triggerBeat",
        "clearFocus",
        "spatialEnter",
        "effects",
        "amortecimento crítico",
    ):
        assert token in stage_text, f"editorial-stage-and-primitives.md missing `{token}`"

    assert re.search(r"borda.*eleva[cç][aã]o|eleva[cç][aã]o.*borda", stage_text, re.IGNORECASE)
    assert re.search(r"proib\w*.*`?linear`?|nunca.*`?linear`?", stage_text, flags=re.IGNORECASE), (
        "editorial-stage-and-primitives.md must forbid `linear` on spatial motion"
    )


def test_visual_primitives_catalog_without_live_ui() -> None:
    stage_text = STAGE_MD.read_text(encoding="utf-8")

    for token in (
        ".bar-fill",
        ".bar-label",
        "stagger",
        "stroke-dashoffset",
        "geometricPrecision",
        "non-scaling-stroke",
        "2,2 px",
        "Bento Grid",
        "comparativo lado a lado",
        "camadas empilhadas",
        "pipeline sequencial",
        "1` conceito",
        "Terminal SUI",
        "lockup",
    ):
        assert token in stage_text, f"editorial-stage-and-primitives.md missing `{token}`"

    assert re.search(r"setas\s+sincronizadas", stage_text, flags=re.IGNORECASE)
    assert re.search(r"tese.*equa[cç][aã]o|equa[cç][aã]o.*tese", stage_text, flags=re.IGNORECASE)


def test_dtcg_tokens_schema_and_compilation() -> None:
    stage_text = STAGE_MD.read_text(encoding="utf-8")

    for token in (
        "brand.tokens.json",
        "2025.10",
        "60-30-10",
        "4,5:1",
        "7:1",
        "11:1",
        "&H00BBGGRR",
        "0xRRGGBB",
        "variáveis CSS",
    ):
        assert token in stage_text, f"editorial-stage-and-primitives.md missing `{token}`"


def test_capture_supersampling_and_bitstream_parity() -> None:
    audio_text = AUDIO_MD.read_text(encoding="utf-8")

    for token in (
        "playwright>=1.66",
        "page.screencast.start",
        "page.screencast.stop",
        "device_scale_factor=2",
        "scale=1920:972:flags=lanczos",
        "libx264",
        "-crf 16",
        "-tune animation",
        "scale=1280:648:flags=lanczos",
        "-preset ultrafast",
        "-crf 24",
        "ffprobe",
        "concat",
        "-c:v copy",
    ):
        assert token in audio_text, f"audio-capture-and-qa.md missing `{token}`"


def test_audio_first_two_stages_and_vertex_adc() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    audio_text = AUDIO_MD.read_text(encoding="utf-8")
    combined = f"{skill_text}\n{audio_text}"

    for token in (
        "--mode draft",
        "US$ 0,00",
        "edge-tts",
        "7.4",
        "WordBoundary",
        "10_000_000.0",
        "--mode studio",
        "google.auth.default",
        "with_quota_project",
        "GCP_PROJECT_ID",
        "global_client",
        "stt_client",
        "gemini-3.8-flash-lite-tts",
        "gemini-3.8-flash-tts",
        "voices.create",
        "store=True",
        "PrebuiltVoiceConfig",
        "lyria-3-pro-preview",
        "interactions.create",
        "store=False",
        "gemini-transcribe-1",
        "gemini-3.5-transcribe",
        "custom_vocabulary",
        "WER",
    ):
        assert token in combined, f"audio docs missing `{token}`"

    assert re.search(r"opt-in.*--mode studio|--mode studio.*direto", combined, re.IGNORECASE)
    assert re.search(r'sem.*"model"|nunca.*"model"', audio_text, flags=re.IGNORECASE)


def test_alignment_subtitles_and_broadcast_mastering() -> None:
    audio_text = AUDIO_MD.read_text(encoding="utf-8")

    for token in (
        "SequenceMatcher",
        "at_word",
        "phrase",
        "occurrence",
        "0,20 s",
        "lead_s",
        "450 ms",
        "silentSpillSec",
        "0,90 s",
        "ValueError",
        "display_replacements",
        ".ass",
        ".srt",
        "PlayResX: 1920",
        "PlayResY: 108",
        "62",
        "cwd",
        "POSIX",
        "1920x1080",
        "1280x720",
        "48 kHz",
        "WAV PCM",
        "min_swell_pause=1.80",
        "asetnsamples=n=256",
        "-/filter_complex",
        "-filter_complex_script",
        "loudnorm",
        "alimiter",
        "192 kHz",
        "level=disabled",
        "-14,0",
        "0,2 LUFS",
        "-1,0 dBTP",
    ):
        assert token in audio_text, f"audio-capture-and-qa.md missing `{token}`"


def test_qa_two_stages_forbidden_terms_and_owasp() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    audio_text = AUDIO_MD.read_text(encoding="utf-8")
    combined = f"{skill_text}\n{audio_text}"

    for token in (
        "120 ms",
        "ebur128=peak=true",
        "blackdetect",
        "freezedetect",
        "silencedetect",
        "scdet=threshold=12.0",
        "Read",
        "contact_sheet_4x3.png",
        "keyframe",
        "Teste Mudo",
        "forbidden_terms",
        "OWASP LLM01",
        "OWASP LLM02",
        "PII",
        "ignorada pelo Git",
    ):
        assert token in combined, f"QA/OWASP docs missing `{token}`"

    assert re.search(
        r"zero\s+credenciais\s+hardcoded|0\s+credenciais\s+hardcoded|API_KEY\s+hardcoded",
        combined,
        flags=re.IGNORECASE,
    )


def test_explainer_video_catalog_entry_and_composition() -> None:
    cat = config.load_catalog(REPO_ROOT)
    assert "explainer-video" in cat.skills
    entry = cat.skills["explainer-video"]
    assert entry.regime == "standalone"
    assert entry.min_profile == 2
    assert entry.detect_hints == ()
    assert entry.external_requirements == (
        "ffmpeg",
        "playwright>=1.66",
        "edge-tts>=7.4",
        "gcp-vertex-ai-adc (--mode studio)",
    )
    for target in (
        "product-video-tutorial",
        "dtcg-design-tokens",
        "dataviz-accessibility-darkmode",
        "changelog-patch-notes",
    ):
        assert target in entry.composes_with

    assert "explainer-video" in cat.skills["product-video-tutorial"].composes_with

    explainer_text = SKILL_MD.read_text(encoding="utf-8")
    product_text = PRODUCT_VIDEO_SKILL_MD.read_text(encoding="utf-8")
    assert "product-video-tutorial" in explainer_text
    assert "explainer-video" in product_text
