"""The canonical README tracks the kit: every pack, every required guard and the kit version.

The Claude and OpenBot READMEs are derived from this file by the exporters, so a stale canonical
README propagates to every variant.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_lists_every_pack() -> None:
    packs = sorted(p.name for p in (ROOT / "harness" / "packs").iterdir() if p.is_dir())
    assert packs
    missing = [name for name in packs if f"| `{name}` |" not in README]
    assert not missing, f"README.md packs table misses: {missing}"


def test_readme_lists_every_required_guard() -> None:
    core = tomllib.loads((ROOT / "harness" / "core.toml").read_text(encoding="utf-8"))
    guards: list[str] = core["controls"]["required_guards"]
    missing = [name for name in guards if f"`{name}`" not in README]
    assert not missing, f"README.md guard list misses: {missing}"


def test_readme_states_kit_version() -> None:
    doctor = (ROOT / "scripts" / "harness" / "doctor.py").read_text(encoding="utf-8")
    match = re.search(r'^KIT_VERSION = "([^"]+)"', doctor, re.MULTILINE)
    assert match
    assert f"**{match.group(1)}**" in README


def test_docs_catalog_md_stays_in_sync_with_catalog_toml() -> None:
    catalog_doc_path = ROOT / "docs" / "CATALOG.md"
    assert catalog_doc_path.is_file(), "missing docs/CATALOG.md"
    catalog_doc = catalog_doc_path.read_text(encoding="utf-8")

    cat = config.load_catalog(ROOT)
    for level in sorted(cat.profiles):
        profile = cat.profiles[level]
        assert profile.name in catalog_doc, f"docs/CATALOG.md misses profile `{profile.name}`"

    for pack_name in sorted(cat.packs):
        assert f"`{pack_name}`" in catalog_doc, f"docs/CATALOG.md misses pack `{pack_name}`"

    for slug in sorted(cat.skills):
        entry = cat.skills[slug]
        assert f"`{slug}`" in catalog_doc, f"docs/CATALOG.md misses skill `{slug}`"
        assert entry.regime in catalog_doc, (
            f"docs/CATALOG.md misses regime `{entry.regime}` for `{slug}`"
        )
