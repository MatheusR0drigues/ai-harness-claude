"""Static offline gate for ODCS v3.x and hybrid data contracts (stdlib-only).

Validates:
  - ODCS v3.x YAML contracts (`apiVersion`, `kind`, `id`, `version` SemVer 2.0.0,
    and `schema` with at least one property declaring `name` + `logicalType`/`physicalType`)
  - Explicit exclusion of OpenAPI/Swagger documents without false positives
  - Hybrid semantic/ontology contracts under `contracts/` (`.md`, `.yaml`, `.yml`, `.json`):
    identifiable header, SemVer 2.0.0 when `version` is present, local cross-references
    confined inside repository root (blocking `../` traversal, absolute paths, and
    escaping symlinks), and LF-normalized `.sha256` sidecar digests

Fails closed on invalid JSON, invalid YAML syntax/indentation, invalid UTF-8, escaping
symlinks, and unreadable files. Returns exit code 0 when clean or when no applicable
contracts exist.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast


def _resolve_harness_dir() -> Path:
    here = Path(__file__).resolve()
    dotdir_runtime = here.parents[3] / "runtime"
    if (dotdir_runtime / "check_secrets.py").is_file():
        return dotdir_runtime
    return here.parents[4] / "scripts" / "harness"


HARNESS_DIR = _resolve_harness_dir()
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

ROOT_MARKERS = (".harness/config.toml", "harness.toml", ".git")
RUNTIME_MISSING = "harness runtime not found (scripts/harness/check_secrets.py)"
BINARY_SNIFF_BYTES = 8192

IGNORE_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "build",
        "dist",
        "raw",
        "docs",
        "tests",
    }
)
YAML_SUFFIXES = frozenset({".yaml", ".yml"})
HYBRID_SUFFIXES = frozenset({".yaml", ".yml", ".json", ".md"})
CONTRACT_DIRS = ("contracts", "schemas")
OPENAPI_FILENAMES = frozenset({"openapi.yaml", "openapi.yml"})

SEMVER_RE = re.compile(
    r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
ODCS_API_VERSION_RE = re.compile(r"^v?3(?:\.\d+)*$")
SHA256_LINE_RE = re.compile(r"^([0-9a-f]{64})[ \t]+(.+)$")
BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-][1-9]?|[1-9][+-]?)?$")
MAPPING_ENTRY_RE = re.compile(
    r"""^(?:(?P<qkey>"[^"]+"|'[^']+')\s*:\s*(?P<qval>.*)|(?P<key>[A-Za-z0-9_.$@/*-]+)\s*:(?:\s+(?P<val>.*)|\s*))$"""
)
MD_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:")
EXTERNAL_URI_RE = re.compile(r"^(?:https?|mailto|data|urn|tel):", re.IGNORECASE)

HEADER_KEYS = frozenset(
    {
        "ontology",
        "semantic",
        "name",
        "id",
        "title",
        "$id",
        "kind",
        "metrics",
        "entities",
        "version",
        "apiVersion",
    }
)
REF_KEYS = frozenset({"$ref", "ref", "source", "schema_ref"})
ODCS_REQUIRED_FIELDS = ("apiVersion", "kind", "id", "version")


@dataclass(frozen=True, slots=True)
class ContractFinding:
    """Structured finding returned by internal contract checks."""

    path: str
    line: int | None
    message: str


@dataclass(frozen=True, slots=True)
class _YamlLine:
    lineno: int
    indent: int
    content: str
    raw: str


class _YamlParseError(Exception):
    def __init__(self, line: int, message: str) -> None:
        super().__init__(message)
        self.line = line
        self.message = message


def _runtime_found() -> bool:
    try:
        importlib.import_module("check_secrets")
    except ImportError:
        return False
    return True


def find_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if any((candidate / marker).exists() for marker in ROOT_MARKERS):
            return candidate
    return current


def _strip_yaml_comment(raw: str) -> str:
    in_single = False
    in_double = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and raw[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            if in_double and ch == '"' and i > 0 and raw[i - 1] == "\\":
                i += 1
                continue
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or raw[i - 1] in (" ", "\t"):
                return raw[:i]
        i += 1
    return raw


def _unquote_scalar(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        inner = val[1:-1]
        if val[0] == "'":
            return inner.replace("''", "'")
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return val


def _parse_inline_val(raw: str) -> object:
    stripped = raw.strip()
    if stripped == "[]":
        return []
    if stripped == "{}":
        return {}
    if stripped.startswith("[") and stripped.endswith("]"):
        inner = stripped[1:-1].strip()
        if not inner:
            return []
        return [_unquote_scalar(part) for part in inner.split(",") if part.strip()]
    return _unquote_scalar(stripped)


def _match_mapping(content: str) -> tuple[str, str] | None:
    match = MAPPING_ENTRY_RE.match(content)
    if match is None:
        return None
    if match.group("qkey") is not None:
        key = _unquote_scalar(match.group("qkey"))
        val = (match.group("qval") or "").strip()
        return key, val
    key = match.group("key")
    val = (match.group("val") or "").strip()
    return key, val


def _is_seq_line(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _tokenize_yaml(text: str) -> list[_YamlLine]:
    tokens: list[_YamlLine] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped_ws = raw_line.lstrip(" \t")
        ws_prefix = raw_line[: len(raw_line) - len(stripped_ws)]
        if "\t" in ws_prefix:
            raise _YamlParseError(lineno, "tabs are not allowed in YAML indentation")
        if not stripped_ws or stripped_ws.startswith("#"):
            continue
        indent = len(ws_prefix)
        if indent == 0 and stripped_ws.strip() in ("---", "..."):
            continue
        no_comment = _strip_yaml_comment(stripped_ws).rstrip()
        if not no_comment:
            continue
        tokens.append(_YamlLine(lineno=lineno, indent=indent, content=no_comment, raw=raw_line))
    return tokens


class _YamlParser:
    def __init__(self, tokens: list[_YamlLine]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

    def parse(self) -> tuple[int, object] | None:
        if self.pos >= self.n:
            return None
        first = self.tokens[self.pos]
        result = self._parse_block(first.indent)
        if self.pos < self.n:
            leftover = self.tokens[self.pos]
            raise _YamlParseError(leftover.lineno, "unexpected indentation or trailing YAML block")
        return result

    def _consume_block_scalar(self, parent_indent: int) -> str:
        lines: list[str] = []
        while self.pos < self.n and self.tokens[self.pos].indent > parent_indent:
            lines.append(self.tokens[self.pos].raw.strip())
            self.pos += 1
        return "\n".join(lines)

    def _parse_block(self, expected_indent: int) -> tuple[int, object]:
        cur = self.tokens[self.pos]
        if _is_seq_line(cur.content):
            return cur.lineno, self._parse_sequence(cur.indent)
        if _match_mapping(cur.content) is not None:
            return cur.lineno, self._parse_mapping(cur.indent)
        raise _YamlParseError(cur.lineno, f"unexpected YAML line '{cur.content}'")

    def _parse_sequence(self, seq_indent: int) -> list[tuple[int, object]]:
        items: list[tuple[int, object]] = []
        while (
            self.pos < self.n
            and self.tokens[self.pos].indent == seq_indent
            and _is_seq_line(self.tokens[self.pos].content)
        ):
            tok = self.tokens[self.pos]
            self.pos += 1
            after_dash = tok.content[1:]
            rest = after_dash.lstrip(" ")
            dash_offset = len(tok.content) - len(rest)
            key_indent = seq_indent + dash_offset

            if not rest:
                if self.pos < self.n and self.tokens[self.pos].indent > seq_indent:
                    _, child = self._parse_block(self.tokens[self.pos].indent)
                    items.append((tok.lineno, child))
                else:
                    items.append((tok.lineno, None))
                continue

            entry = _match_mapping(rest)
            if entry is not None:
                key, raw_val = entry
                item_map: dict[str, tuple[int, object]] = {}
                item_map[key] = (tok.lineno, self._parse_mapping_value(raw_val, key_indent))
                if (
                    self.pos < self.n
                    and self.tokens[self.pos].indent == key_indent
                    and not _is_seq_line(self.tokens[self.pos].content)
                ):
                    extra = self._parse_mapping(key_indent)
                    item_map.update(extra)
                items.append((tok.lineno, item_map))
                continue

            items.append((tok.lineno, _parse_inline_val(rest)))
        return items

    def _parse_mapping_value(self, raw_val: str, map_indent: int) -> object:
        if BLOCK_SCALAR_RE.match(raw_val):
            return self._consume_block_scalar(map_indent)
        if raw_val == "":
            if self.pos < self.n:
                nxt = self.tokens[self.pos]
                if nxt.indent > map_indent or (
                    nxt.indent == map_indent and _is_seq_line(nxt.content)
                ):
                    _, child = self._parse_block(nxt.indent)
                    return child
            return None
        return _parse_inline_val(raw_val)

    def _parse_mapping(self, map_indent: int) -> dict[str, tuple[int, object]]:
        mapping: dict[str, tuple[int, object]] = {}
        while self.pos < self.n and self.tokens[self.pos].indent == map_indent:
            tok = self.tokens[self.pos]
            if _is_seq_line(tok.content):
                break
            entry = _match_mapping(tok.content)
            if entry is None:
                raise _YamlParseError(tok.lineno, f"invalid YAML mapping line '{tok.content}'")
            self.pos += 1
            key, raw_val = entry
            val = self._parse_mapping_value(raw_val, map_indent)
            mapping[key] = (tok.lineno, val)
        return mapping


def _parse_yaml(text: str) -> object | None:
    tokens = _tokenize_yaml(text)
    if not tokens:
        return None
    parsed = _YamlParser(tokens).parse()
    return parsed[1] if parsed is not None else None


def _is_empty_val(val: object) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip() == ""
    if isinstance(val, (list, dict)):
        return len(cast(list[object] | dict[object, object], val)) == 0
    return False


def _is_openapi_doc(doc: object, filename: str) -> bool:
    if Path(filename).name.lower() in OPENAPI_FILENAMES:
        return True
    if isinstance(doc, dict):
        mapping = cast(dict[str, object], doc)
        return "openapi" in mapping or "swagger" in mapping
    return False


def _is_odcs_filename(filename: str) -> bool:
    lower_name = Path(filename).name.lower()
    return ("odcs" in lower_name or lower_name.startswith("datacontract")) and (
        lower_name.endswith(".yaml") or lower_name.endswith(".yml")
    )


def _is_odcs_mapping(doc: dict[str, tuple[int, object]], filename: str) -> bool:
    if _is_odcs_filename(filename):
        return True
    if "apiVersion" in doc:
        api_val = doc["apiVersion"][1]
        if isinstance(api_val, str) and ODCS_API_VERSION_RE.match(api_val.strip()):
            return True
    if "kind" in doc:
        kind_val = doc["kind"][1]
        if isinstance(kind_val, str) and kind_val.strip().lower() == "datacontract":
            return True
    return "schema" in doc and "ontology" not in doc and "semantic" not in doc


def check_odcs_text(text: str, filename: str = "<odcs>") -> list[tuple[int, str]]:
    """Validate an ODCS v3.x YAML contract and return `(line, message)` tuples."""
    clean = text.lstrip("\ufeff")
    try:
        parsed = _parse_yaml(clean)
    except _YamlParseError as exc:
        return [(exc.line, f"invalid YAML syntax: {exc.message}")]

    if parsed is None:
        return [(1, f"empty ODCS contract '{filename}'")]
    if not isinstance(parsed, dict):
        return [(1, "ODCS contract root must be a YAML mapping")]

    doc = cast(dict[str, tuple[int, object]], parsed)
    if _is_openapi_doc(doc, filename):
        return []

    findings: list[tuple[int, str]] = []
    for req in ODCS_REQUIRED_FIELDS:
        if req not in doc or _is_empty_val(doc[req][1]):
            findings.append((1, f"missing required ODCS field '{req}'"))

    if "apiVersion" in doc and not _is_empty_val(doc["apiVersion"][1]):
        api_line, api_val = doc["apiVersion"]
        if not isinstance(api_val, str) or not ODCS_API_VERSION_RE.match(api_val.strip()):
            findings.append((api_line, f"apiVersion '{api_val}' must be ODCS v3.x (e.g. v3.2.0)"))

    if "kind" in doc and not _is_empty_val(doc["kind"][1]):
        kind_line, kind_val = doc["kind"]
        if not isinstance(kind_val, str) or kind_val.strip().lower() != "datacontract":
            findings.append((kind_line, f"kind '{kind_val}' must be 'DataContract'"))

    if "version" in doc and not _is_empty_val(doc["version"][1]):
        ver_line, ver_val = doc["version"]
        if not isinstance(ver_val, str) or not SEMVER_RE.fullmatch(ver_val.strip()):
            findings.append((ver_line, f"version '{ver_val}' must follow SemVer 2.0.0"))

    if "schema" not in doc or _is_empty_val(doc["schema"][1]):
        findings.append((1, "missing required ODCS field 'schema'"))
    else:
        schema_line, schema_val = doc["schema"]
        dataset_entries: list[tuple[int, dict[str, tuple[int, object]]]] = []
        if isinstance(schema_val, list):
            for entry_line, entry_obj in cast(list[tuple[int, object]], schema_val):
                if isinstance(entry_obj, dict):
                    dataset_entries.append(
                        (entry_line, cast(dict[str, tuple[int, object]], entry_obj))
                    )
        elif isinstance(schema_val, dict):
            for entry_line, entry_obj in cast(dict[str, tuple[int, object]], schema_val).values():
                if isinstance(entry_obj, dict):
                    dataset_entries.append(
                        (entry_line, cast(dict[str, tuple[int, object]], entry_obj))
                    )
        else:
            findings.append((schema_line, "'schema' must be a list or mapping of datasets"))

        typed_count = 0
        untyped_reported = False
        for _ds_line, ds_map in dataset_entries:
            props_tuple: tuple[int, object] | None = None
            for prop_key in ("properties", "columns", "fields"):
                if prop_key in ds_map:
                    props_tuple = ds_map[prop_key]
                    break
            if props_tuple is None:
                continue
            props_line, props_val = props_tuple
            prop_items: list[tuple[int, dict[str, tuple[int, object]]]] = []
            if isinstance(props_val, list):
                for p_line, p_obj in cast(list[tuple[int, object]], props_val):
                    if isinstance(p_obj, dict):
                        prop_items.append((p_line, cast(dict[str, tuple[int, object]], p_obj)))
            elif isinstance(props_val, dict):
                for p_name, (p_line, p_obj) in cast(
                    dict[str, tuple[int, object]], props_val
                ).items():
                    if isinstance(p_obj, dict):
                        p_dict = dict(cast(dict[str, tuple[int, object]], p_obj))
                        p_dict.setdefault("name", (p_line, p_name))
                        prop_items.append((p_line, p_dict))
            if not prop_items:
                findings.append((props_line, "schema properties list must not be empty"))
                untyped_reported = True
                continue

            for p_line, p_map in prop_items:
                name_ok = "name" in p_map and not _is_empty_val(p_map["name"][1])
                type_ok = (
                    "logicalType" in p_map and not _is_empty_val(p_map["logicalType"][1])
                ) or ("physicalType" in p_map and not _is_empty_val(p_map["physicalType"][1]))
                if name_ok and type_ok:
                    typed_count += 1
                elif not name_ok:
                    findings.append((p_line, "schema property must declare a non-empty 'name'"))
                    untyped_reported = True
                else:
                    p_name = p_map["name"][1]
                    findings.append(
                        (
                            p_line,
                            f"schema property '{p_name}' must declare"
                            " 'logicalType' or 'physicalType'",
                        )
                    )
                    untyped_reported = True

        if typed_count == 0 and not untyped_reported:
            findings.append(
                (
                    schema_line,
                    "schema must define at least one property with 'name' and"
                    " 'logicalType' or 'physicalType'",
                )
            )

    findings.sort(key=lambda item: (item[0], item[1]))
    return findings


def _display_rel(candidate: Path, root_resolved: Path) -> str:
    try:
        return candidate.relative_to(root_resolved).as_posix()
    except ValueError:
        return candidate.as_posix()


def _has_symlink_component(root: Path, rel_path: Path) -> bool:
    current = root
    for part in rel_path.parts:
        current = current / part
        if current.is_symlink() or os.path.islink(current):
            return True
    return False


def _path_uses_symlink(candidate: Path, root_resolved: Path) -> bool:
    if candidate.is_symlink() or os.path.islink(candidate):
        return True
    if candidate.is_relative_to(root_resolved):
        cur = root_resolved
        for part in candidate.relative_to(root_resolved).parts:
            cur = cur / part
            if cur.is_symlink() or os.path.islink(cur):
                return True
    return False


def _lf_sha256_bytes(raw: bytes) -> str:
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


def _collect_yaml_meta(
    node: object,
    versions: list[tuple[int, str]],
    refs: list[tuple[int, str]],
    *,
    depth: int = 0,
) -> None:
    if isinstance(node, dict):
        mapping = cast(dict[str, tuple[int, object]], node)
        for key, (lineno, val) in mapping.items():
            if key == "version" and depth <= 2 and val is not None:
                versions.append((lineno, str(val)))
            if key in REF_KEYS:
                if isinstance(val, str):
                    refs.append((lineno, val))
                elif isinstance(val, list):
                    for item_line, item_val in cast(list[tuple[int, object]], val):
                        if isinstance(item_val, str):
                            refs.append((item_line, item_val))
            _collect_yaml_meta(cast(object, val), versions, refs, depth=depth + 1)
    elif isinstance(node, list):
        for _, item in cast(list[tuple[int, object]], node):
            _collect_yaml_meta(item, versions, refs, depth=depth + 1)


def _collect_json_meta(
    node: object,
    versions: list[tuple[int, str]],
    refs: list[tuple[int, str]],
    *,
    depth: int = 0,
) -> None:
    if isinstance(node, dict):
        mapping = cast(dict[str, object], node)
        for key, val in mapping.items():
            if key == "version" and depth <= 2 and val is not None:
                versions.append((1, str(val)))
            if key in REF_KEYS:
                if isinstance(val, str):
                    refs.append((1, val))
                elif isinstance(val, list):
                    for item in cast(list[object], val):
                        if isinstance(item, str):
                            refs.append((1, item))
            _collect_json_meta(cast(object, val), versions, refs, depth=depth + 1)
    elif isinstance(node, list):
        for item in cast(list[object], node):
            _collect_json_meta(item, versions, refs, depth=depth + 1)


def _verify_sidecar_for_contract(
    contract_rel: str,
    contract_bytes: bytes,
    sidecar: Path,
    root_resolved: Path,
) -> list[str]:
    sidecar_rel = _display_rel(sidecar, root_resolved)
    try:
        sidecar_rel_path = sidecar.relative_to(root_resolved)
    except ValueError:
        return [f"{contract_rel}: sidecar '{sidecar_rel}' is outside repository root"]
    if _has_symlink_component(root_resolved, sidecar_rel_path) or sidecar.is_symlink():
        try:
            resolved_sc = sidecar.resolve(strict=True)
            resolved_sc.relative_to(root_resolved)
        except (OSError, ValueError):
            return [f"{contract_rel}: sidecar '{sidecar_rel}' symlink escapes repository root"]

    try:
        sc_bytes = sidecar.read_bytes()
    except OSError as exc:
        return [f"{contract_rel}: cannot read sidecar '{sidecar_rel}' ({exc})"]
    if b"\x00" in sc_bytes[:BINARY_SNIFF_BYTES]:
        return [f"{contract_rel}: binary content in sidecar '{sidecar_rel}'"]
    try:
        sc_text = sc_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [f"{contract_rel}: invalid UTF-8 in sidecar '{sidecar_rel}'"]

    actual_digest = _lf_sha256_bytes(contract_bytes)
    findings: list[str] = []
    entries = 0
    for lineno, line in enumerate(sc_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = SHA256_LINE_RE.fullmatch(stripped)
        if match is None:
            findings.append(f"{contract_rel}: invalid sha256 format in '{sidecar_rel}:{lineno}'")
            continue
        entries += 1
        expected_digest, raw_target = match.group(1), match.group(2).strip()
        if (
            raw_target.startswith("/")
            or "\\" in raw_target
            or DRIVE_PATH_RE.match(raw_target)
            or ".." in raw_target.split("/")
        ):
            findings.append(
                f"{contract_rel}: unsafe sidecar target '{raw_target}' in '{sidecar_rel}:{lineno}'"
            )
            continue
        target_norm = Path(os.path.normpath(root_resolved / raw_target))
        if not target_norm.is_relative_to(root_resolved):
            findings.append(
                f"{contract_rel}: sidecar target '{raw_target}' escapes repository root"
            )
            continue
        if actual_digest != expected_digest:
            findings.append(
                f"{contract_rel}: SHA-256 mismatch in '{sidecar_rel}:{lineno}'"
                f" (expected {expected_digest[:12]}, got {actual_digest[:12]})"
            )
    if entries == 0:
        findings.append(f"{contract_rel}: sidecar '{sidecar_rel}' contains no digest entries")
    return findings


def _check_raw_symlink_components(
    base: Path,
    raw_rel: str,
    root_resolved: Path,
    rel_disp: str,
    lineno: int,
    raw_ref: str,
) -> tuple[bool, str | None]:
    has_symlink = False
    cur = base
    for part in (p for p in raw_rel.split("/") if p and p != "."):
        cur = cur / part
        if cur.is_symlink() or os.path.islink(cur):
            has_symlink = True
            try:
                resolved_comp = cur.resolve(strict=True)
            except OSError:
                return True, f"{rel_disp}:{lineno}: unresolvable symlink reference '{raw_ref}'"
            if not resolved_comp.is_relative_to(root_resolved):
                return True, (
                    f"{rel_disp}:{lineno}: symlink reference '{raw_ref}' escapes repository root"
                )
    return has_symlink, None


def _validate_local_ref(
    raw_ref: str,
    lineno: int,
    rel_disp: str,
    contract_parent: Path,
    root_resolved: Path,
) -> str | None:
    cleaned = raw_ref.strip().split("#", 1)[0].split("?", 1)[0].strip()
    if not cleaned or raw_ref.strip().startswith("#"):
        return None
    if EXTERNAL_URI_RE.match(cleaned):
        return None
    if cleaned.startswith("/") or "\\" in cleaned or DRIVE_PATH_RE.match(cleaned):
        return f"{rel_disp}:{lineno}: absolute or unsafe local reference '{raw_ref}' is forbidden"

    def _check_base_candidate(base: Path) -> tuple[bool, str | None]:
        has_symlink, raw_err = _check_raw_symlink_components(
            base, cleaned, root_resolved, rel_disp, lineno, raw_ref
        )
        if raw_err is not None:
            return False, raw_err

        cand = base / cleaned
        if has_symlink or cand.is_symlink() or os.path.islink(cand):
            try:
                resolved_target = cand.resolve(strict=True)
            except OSError:
                return False, f"{rel_disp}:{lineno}: unresolvable symlink reference '{raw_ref}'"
            if not resolved_target.is_relative_to(root_resolved):
                return False, (
                    f"{rel_disp}:{lineno}: symlink reference '{raw_ref}' escapes repository root"
                )
            if not resolved_target.is_file():
                return False, f"{rel_disp}:{lineno}: local reference '{raw_ref}' is not a file"
            return True, None

        norm = Path(os.path.normpath(cand))
        if not norm.is_relative_to(root_resolved):
            return False, (
                f"{rel_disp}:{lineno}: local reference '{raw_ref}' escapes repository root"
            )
        norm_rel = norm.relative_to(root_resolved)
        if _has_symlink_component(root_resolved, norm_rel):
            try:
                resolved_target = cand.resolve(strict=True)
            except OSError:
                return False, f"{rel_disp}:{lineno}: unresolvable symlink reference '{raw_ref}'"
            if not resolved_target.is_relative_to(root_resolved):
                return False, (
                    f"{rel_disp}:{lineno}: symlink reference '{raw_ref}' escapes repository root"
                )
            if not resolved_target.is_file():
                return False, f"{rel_disp}:{lineno}: local reference '{raw_ref}' is not a file"
            return True, None

        if cand.exists():
            try:
                resolved_target = cand.resolve(strict=True)
            except OSError:
                return False, f"{rel_disp}:{lineno}: cannot resolve local reference '{raw_ref}'"
            if not resolved_target.is_relative_to(root_resolved):
                return False, (
                    f"{rel_disp}:{lineno}: local reference '{raw_ref}' escapes repository root"
                )
            if not resolved_target.is_file():
                return False, f"{rel_disp}:{lineno}: local reference '{raw_ref}' is not a file"
            return True, None
        return False, None

    ok, err = _check_base_candidate(contract_parent)
    if err is not None:
        return err
    if ok:
        return None

    if not cleaned.startswith(("./", "../")):
        ok_root, err_root = _check_base_candidate(root_resolved)
        if err_root is not None:
            return err_root
        if ok_root:
            return None

    return f"{rel_disp}:{lineno}: missing local reference '{raw_ref}'"


def _extract_markdown_frontmatter(text: str) -> tuple[str | None, int, list[tuple[int, str]]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, 1, [(idx, ln) for idx, ln in enumerate(lines, start=1)]
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            fm_text = "\n".join(lines[1:idx])
            body = [(b_idx, lines[b_idx - 1]) for b_idx in range(idx + 2, len(lines) + 1)]
            return fm_text, 2, body
    return None, 1, [(idx, ln) for idx, ln in enumerate(lines, start=1)]


def check_hybrid_contract(path: Path, root: Path) -> list[str]:
    """Validate a hybrid semantic/ontology contract (`.md`, `.yaml`, `.yml`, `.json`)."""
    try:
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        return [f"{path.as_posix()}:1: unable to resolve repository root ({exc})"]

    candidate = path if path.is_absolute() else (root_resolved / path)
    norm_path = Path(os.path.normpath(candidate))
    rel_disp = _display_rel(norm_path, root_resolved)
    if not norm_path.is_relative_to(root_resolved):
        return [f"{rel_disp}:1: contract path escapes repository root"]

    try:
        rel_path = norm_path.relative_to(root_resolved)
    except ValueError:
        return [f"{rel_disp}:1: contract path escapes repository root"]

    if _has_symlink_component(root_resolved, rel_path) or candidate.is_symlink():
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            return [f"{rel_disp}:1: unresolvable symlink ({exc})"]
        if not resolved.is_relative_to(root_resolved):
            return [f"{rel_disp}:1: symlink escapes repository root"]
    else:
        try:
            resolved = norm_path.resolve(strict=True)
        except OSError as exc:
            return [f"{rel_disp}:1: unable to resolve file ({exc})"]
        if not resolved.is_relative_to(root_resolved):
            return [f"{rel_disp}:1: path escapes repository root"]

    if not resolved.is_file():
        return [f"{rel_disp}:1: contract target is not a regular file"]

    try:
        raw_bytes = resolved.read_bytes()
    except OSError as exc:
        return [f"{rel_disp}:1: unable to read file ({exc})"]

    if b"\x00" in raw_bytes[:BINARY_SNIFF_BYTES]:
        return [f"{rel_disp}:1: binary content is not valid contract text"]

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [f"{rel_disp}:1: invalid UTF-8 encoding"]

    findings: list[str] = []
    suffix = resolved.suffix.lower()
    versions: list[tuple[int, str]] = []
    refs: list[tuple[int, str]] = []
    has_header = False

    if suffix == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            return [f"{rel_disp}:{exc.lineno}: invalid JSON ({exc.msg})"]
        if not isinstance(obj, dict):
            return [f"{rel_disp}:1: JSON contract root must be an object"]
        json_map = cast(dict[str, object], obj)
        if _is_openapi_doc(json_map, rel_disp):
            return []
        has_header = any(k in json_map and not _is_empty_val(json_map[k]) for k in HEADER_KEYS)
        _collect_json_meta(json_map, versions, refs)
    elif suffix in YAML_SUFFIXES:
        try:
            parsed = _parse_yaml(text)
        except _YamlParseError as exc:
            return [f"{rel_disp}:{exc.line}: invalid YAML syntax: {exc.message}"]
        if not isinstance(parsed, dict):
            return [f"{rel_disp}:1: YAML contract root must be a mapping"]
        yaml_map = cast(dict[str, tuple[int, object]], parsed)
        if _is_openapi_doc(yaml_map, rel_disp):
            return []
        has_header = any(k in yaml_map and not _is_empty_val(yaml_map[k][1]) for k in HEADER_KEYS)
        _collect_yaml_meta(yaml_map, versions, refs)
    elif suffix == ".md":
        fm_text, fm_offset, body_lines = _extract_markdown_frontmatter(text)
        if fm_text is not None:
            try:
                fm_parsed = _parse_yaml(fm_text)
            except _YamlParseError as exc:
                return [
                    f"{rel_disp}:{exc.line + fm_offset - 1}:"
                    f" invalid YAML frontmatter: {exc.message}"
                ]
            if isinstance(fm_parsed, dict):
                fm_map = cast(dict[str, tuple[int, object]], fm_parsed)
                if any(k in fm_map and not _is_empty_val(fm_map[k][1]) for k in HEADER_KEYS):
                    has_header = True
                fm_versions: list[tuple[int, str]] = []
                fm_refs: list[tuple[int, str]] = []
                _collect_yaml_meta(fm_map, fm_versions, fm_refs)
                versions.extend((ln + fm_offset - 1, val) for ln, val in fm_versions)
                refs.extend((ln + fm_offset - 1, val) for ln, val in fm_refs)
        for lineno, line_text in body_lines:
            if MD_HEADING_RE.match(line_text):
                has_header = True
            for link_match in MD_LINK_RE.finditer(line_text):
                target = link_match.group(1).strip()
                if " " in target and not target.startswith("<"):
                    target = target.split(" ", 1)[0]
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1].strip()
                refs.append((lineno, target))
    else:
        return []

    if not has_header:
        findings.append(
            f"{rel_disp}:1: missing identifiable contract header"
            " (metadata keys or Markdown heading)"
        )

    for ver_line, ver_val in versions:
        if not SEMVER_RE.fullmatch(ver_val.strip()):
            findings.append(f"{rel_disp}:{ver_line}: version '{ver_val}' must follow SemVer 2.0.0")

    for ref_line, raw_ref in refs:
        ref_err = _validate_local_ref(raw_ref, ref_line, rel_disp, norm_path.parent, root_resolved)
        if ref_err is not None:
            findings.append(ref_err)

    sidecar_path = Path(f"{norm_path}.sha256")
    if sidecar_path.is_symlink() or sidecar_path.exists():
        findings.extend(
            _verify_sidecar_for_contract(rel_disp, raw_bytes, sidecar_path, root_resolved)
        )

    return findings


def _is_ignored_rel(rel: Path) -> bool:
    return any(part in IGNORE_DIRS for part in rel.parts)


def _collect_targets(
    root_resolved: Path, paths: Iterable[Path] | None
) -> tuple[list[tuple[Path, str]], list[str]]:
    targets: list[tuple[Path, str]] = []
    errors: list[str] = []
    seen: set[Path] = set()

    def register(candidate: Path) -> None:
        uses_symlink = _path_uses_symlink(candidate, root_resolved)
        norm = Path(os.path.normpath(candidate))
        rel_disp = _display_rel(candidate if uses_symlink else norm, root_resolved)
        if uses_symlink:
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                errors.append(f"{rel_disp}:1: unable to resolve symlink ({exc})")
                return
            if not resolved.is_relative_to(root_resolved):
                errors.append(f"{rel_disp}:1: symlink escapes repository root")
                return
        else:
            if not norm.is_relative_to(root_resolved):
                errors.append(f"{rel_disp}:1: target path is outside repository root")
                return
            rel = norm.relative_to(root_resolved)
            if _has_symlink_component(root_resolved, rel):
                try:
                    resolved = candidate.resolve(strict=True)
                except OSError as exc:
                    errors.append(f"{rel_disp}:1: unable to resolve symlink ({exc})")
                    return
                if not resolved.is_relative_to(root_resolved):
                    errors.append(f"{rel_disp}:1: symlink escapes repository root")
                    return
            else:
                try:
                    resolved = norm.resolve(strict=True)
                except OSError as exc:
                    errors.append(f"{rel_disp}:1: unable to resolve target ({exc})")
                    return
                if not resolved.is_relative_to(root_resolved):
                    errors.append(f"{rel_disp}:1: target path is outside repository root")
                    return
        if not resolved.is_file():
            return
        if resolved in seen:
            return
        seen.add(resolved)
        targets.append((resolved, _display_rel(resolved, root_resolved)))

    def walk_dir(start_dir: Path, *, all_hybrid: bool) -> None:
        rel_disp = _display_rel(start_dir, root_resolved)
        uses_symlink = _path_uses_symlink(start_dir, root_resolved)
        try:
            res_dir = start_dir.resolve(strict=True)
        except OSError as exc:
            errors.append(f"{rel_disp}:1: unable to resolve directory ({exc})")
            return
        if not res_dir.is_relative_to(root_resolved):
            if uses_symlink:
                errors.append(f"{rel_disp}:1: symlink escapes repository root")
            else:
                errors.append(f"{rel_disp}:1: directory path is outside repository root")
            return
        if not res_dir.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(start_dir, followlinks=False):
            base = Path(dirpath)
            kept: list[str] = []
            for dname in sorted(dirnames):
                if dname in IGNORE_DIRS:
                    continue
                dpath = base / dname
                if dpath.is_symlink():
                    try:
                        dres = dpath.resolve(strict=True)
                    except OSError as exc:
                        errors.append(f"{_display_rel(dpath, root_resolved)}:1: {exc}")
                        continue
                    if not dres.is_relative_to(root_resolved):
                        errors.append(
                            f"{_display_rel(dpath, root_resolved)}:1: "
                            "symlink escapes repository root"
                        )
                    continue
                kept.append(dname)
            dirnames[:] = kept
            for fname in sorted(filenames):
                fpath = base / fname
                suffix = fpath.suffix.lower()
                if (all_hybrid and suffix in HYBRID_SUFFIXES) or (
                    not all_hybrid and _is_odcs_filename(fname)
                ):
                    register(fpath)

    if paths:
        for raw_item in paths:
            candidate = raw_item if raw_item.is_absolute() else (root_resolved / raw_item)
            if candidate.is_dir():
                walk_dir(candidate, all_hybrid=True)
            else:
                register(candidate)
        return targets, errors

    for dirname in CONTRACT_DIRS:
        sub = root_resolved / dirname
        if sub.is_symlink() or sub.exists():
            walk_dir(sub, all_hybrid=True)

    walk_dir(root_resolved, all_hybrid=False)
    return targets, errors


def check_paths(root: Path, paths: Iterable[Path] | None = None) -> list[str]:
    """Validate ODCS and hybrid data contracts under `root`."""
    try:
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        return [f"{root.as_posix()}:1: unable to resolve root directory ({exc})"]
    if not root_resolved.is_dir():
        return [f"{root.as_posix()}:1: root path is not a directory"]

    targets, findings = _collect_targets(root_resolved, paths)
    for target_path, rel_disp in targets:
        try:
            rel_parts = Path(rel_disp).parts
        except ValueError:
            rel_parts = ()
        if _is_ignored_rel(Path(rel_disp)):
            continue

        if Path(rel_disp).name.lower() in OPENAPI_FILENAMES:
            continue

        try:
            raw_bytes = target_path.read_bytes()
        except OSError as exc:
            findings.append(f"{rel_disp}:1: unable to read file ({exc})")
            continue

        if b"\x00" in raw_bytes[:BINARY_SNIFF_BYTES]:
            findings.append(f"{rel_disp}:1: binary content is not valid contract text")
            continue

        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            findings.append(f"{rel_disp}:1: invalid UTF-8 encoding")
            continue

        suffix = target_path.suffix.lower()
        in_contracts = bool(rel_parts and rel_parts[0] == "contracts")

        if suffix in YAML_SUFFIXES:
            try:
                parsed = _parse_yaml(text)
            except _YamlParseError as exc:
                findings.append(f"{rel_disp}:{exc.line}: invalid YAML syntax: {exc.message}")
                continue

            if _is_openapi_doc(parsed, rel_disp):
                continue

            if isinstance(parsed, dict):
                yaml_map = cast(dict[str, tuple[int, object]], parsed)
                if _is_odcs_mapping(yaml_map, rel_disp):
                    for line_no, msg in check_odcs_text(text, rel_disp):
                        findings.append(f"{rel_disp}:{line_no}: {msg}")
                    sidecar = Path(f"{target_path}.sha256")
                    if in_contracts and (sidecar.is_symlink() or sidecar.exists()):
                        findings.extend(
                            _verify_sidecar_for_contract(
                                rel_disp, raw_bytes, sidecar, root_resolved
                            )
                        )
                    continue

            if in_contracts:
                findings.extend(check_hybrid_contract(target_path, root_resolved))
            elif _is_odcs_filename(rel_disp):
                for line_no, msg in check_odcs_text(text, rel_disp):
                    findings.append(f"{rel_disp}:{line_no}: {msg}")
        elif suffix in (".json", ".md") and in_contracts:
            findings.extend(check_hybrid_contract(target_path, root_resolved))

    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static offline sanity check for ODCS v3.x and hybrid data contracts."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="Optional target contract files or directories.",
    )
    parser.add_argument("--root", type=Path, default=None, help="Project root directory.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not _runtime_found():
        print(RUNTIME_MISSING, file=sys.stderr)
        return 1

    root = find_root(args.root)
    violations = check_paths(root, args.paths or None)
    if violations:
        for item in violations:
            print(f"[data-contracts-sanity] {item}", file=sys.stderr)
        return 1
    print("DATA CONTRACTS SANITY CHECK PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
