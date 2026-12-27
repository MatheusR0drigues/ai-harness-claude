"""Verifica antipadroes PySpark, Spark SQL e notebooks (.py, .ipynb, .sql)."""

from __future__ import annotations

import argparse
import ast
import bisect
import importlib
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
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
ALLOW_MARKER = "spark-antipatterns: allow"
DEFAULT_MAX_NOTEBOOK_LINES = 250
TARGET_SUFFIXES = frozenset({".py", ".ipynb", ".sql"})
FINAL_LAYER_SEGMENTS = frozenset({"gold", "platinum", "views"})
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
SPARK_ROOT_NAMES = frozenset({"spark"})
SPARK_CHAIN_METHODS = frozenset(
    {
        "table",
        "sql",
        "read",
        "readStream",
        "createDataFrame",
        "select",
        "selectExpr",
        "filter",
        "where",
        "groupBy",
        "groupby",
        "agg",
        "join",
        "withColumn",
        "withColumnRenamed",
        "dropDuplicates",
        "repartition",
        "coalesce",
        "orderBy",
        "sort",
        "distinct",
        "union",
        "unionByName",
        "toDF",
    }
)
SCHEMA_DRIFT_OPTIONS = frozenset({"mergeschema", "overwriteschema"})
NON_PYTHON_MAGICS = frozenset(
    {"md", "sh", "bash", "fs", "run", "pip", "conda", "scala", "r", "lsmagic"}
)

COMMAND_LINE_RE = re.compile(r"^\s*#\s*COMMAND\s*-+\s*$")
MAGIC_LINE_RE = re.compile(r"^\s*#\s*MAGIC(?:[ \t]?(.*))?$")
SQL_MAGIC_PREFIX_RE = re.compile(r"^(?:%%sql|%sql)(?:[ \t]+(.*))?$", re.IGNORECASE)
PYTHON_MAGIC_PREFIX_RE = re.compile(r"^(?:%%python|%python)(?:[ \t]+.*)?$", re.IGNORECASE)
ANY_MAGIC_PREFIX_RE = re.compile(r"^%{1,2}([A-Za-z_][A-Za-z0-9_]*)\b")

SQL_INPUT_FILE_NAME_RE = re.compile(r"\binput_file_name\s*\(", re.IGNORECASE)
SQL_OPTIONS_BLOCK_RE = re.compile(r"\b(?:OPTIONS|TBLPROPERTIES)\s*\(", re.IGNORECASE)
SQL_OPTION_KV_RE = re.compile(
    r"""(?:['"](?:delta\.)?(inferSchema|mergeSchema|overwriteSchema)['"]"""
    r"""|\b(?:delta\.)?(inferSchema|mergeSchema|overwriteSchema)\b)"""
    r"""\s*=\s*['"]?true['"]?\b""",
    re.IGNORECASE,
)
SQL_SET_OPTION_RE = re.compile(
    r"\bSET\s+(?:[A-Za-z0-9_.]*\.)?(inferSchema|mergeSchema|overwriteSchema)\s*=\s*['\"]?true['\"]?\b",
    re.IGNORECASE,
)
SQL_SET_DYNAMIC_RE = re.compile(
    r"\bSET\s+spark\.sql\.sources\.partitionOverwriteMode\s*=",
    re.IGNORECASE,
)
SQL_REPLACE_WHERE_RE = re.compile(r"\bREPLACE\s+WHERE\b", re.IGNORECASE)
SQL_CREATE_VIEW_RE = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:GLOBAL\s+)?TEMPORARY\s+)?VIEW\b",
    re.IGNORECASE,
)
SQL_SELECT_STAR_RE = re.compile(
    r"\bSELECT\s+(?:DISTINCT\s+)?(?:[A-Za-z_][\w]*\.\s*)?\*",
    re.IGNORECASE,
)
SQL_EXPECT_RE = re.compile(r"\bEXPECT\s*\(", re.IGNORECASE)
SQL_ON_VIOLATION_RE = re.compile(
    r"\bON\s+VIOLATION\s+(?:DROP\s+ROW|FAIL\s+UPDATE)\b",
    re.IGNORECASE,
)
SQL_CLAUSE_STOP_KW_RE = re.compile(r"\b(?:CONSTRAINT|AS)\b", re.IGNORECASE)
SQL_NOT_IN_SELECT_RE = re.compile(r"\bNOT\s+IN\s*\(\s*SELECT\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SparkFinding:
    """Structured finding for static Spark/SQL/notebook checks."""

    line: int
    message: str
    cell: int | None = None


@dataclass(frozen=True, slots=True)
class _SqlSegment:
    start_line: int
    text: str


def _runtime_found() -> bool:
    """The candidate listing and the binary rule come from `scripts/harness/check_secrets.py`."""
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


def _display_rel(candidate: Path, root_resolved: Path) -> str:
    try:
        return candidate.relative_to(root_resolved).as_posix()
    except ValueError:
        return candidate.as_posix()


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


def _is_ignored(path: Path, root: Path) -> bool:
    try:
        rel_parts = Path(os.path.normpath(path)).relative_to(root.resolve()).parts
    except ValueError:
        try:
            rel_parts = path.resolve().relative_to(root.resolve()).parts
        except ValueError:
            rel_parts = path.parts
    return any(part in IGNORE_DIRS for part in rel_parts)


def iter_python_files(root: Path, paths: Iterable[Path] | None = None) -> list[Path]:
    """Return target `.py` files under `root` (kept for backward compatibility)."""
    targets, _errors = _iter_target_files(root, paths)
    return [p for p in targets if p.suffix.lower() == ".py"]


def _iter_target_files(
    root: Path, paths: Iterable[Path] | None = None
) -> tuple[list[Path], list[str]]:
    import check_secrets

    root_resolved = root.resolve()
    collected: list[Path] = []
    errors: list[str] = []
    seen_errors: set[str] = set()

    def record_error(msg: str) -> None:
        if msg not in seen_errors:
            seen_errors.add(msg)
            errors.append(msg)

    def walk_checked(start_dir: Path, *, use_gitignore: bool, symlinks_only: bool = False) -> None:
        rules = check_secrets.load_gitignore(root_resolved) if use_gitignore else []
        ignored_cache: dict[tuple[str, bool], bool] = {}

        def _gitignored(path_obj: Path) -> bool:
            if not use_gitignore:
                return False
            rel = _display_rel(path_obj, root_resolved)
            return bool(check_secrets.is_ignored(rel, rules, ignored_cache))

        for dirpath, dirnames, filenames in os.walk(start_dir, followlinks=False):
            base = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname in IGNORE_DIRS or check_secrets.should_prune_dir(base, dname):
                    continue
                dpath = base / dname
                if _gitignored(dpath):
                    continue
                if dpath.is_symlink() or os.path.islink(dpath):
                    rel_d = _display_rel(dpath, root_resolved)
                    try:
                        dresolved = dpath.resolve(strict=True)
                    except OSError as exc:
                        record_error(f"{rel_d}:1: symlink nao resolvivel ({exc})")
                        continue
                    if not dresolved.is_relative_to(root_resolved):
                        record_error(f"{rel_d}:1: symlink escapa da raiz do repositorio")
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                fpath = base / fname
                if fpath.suffix.lower() not in TARGET_SUFFIXES:
                    continue
                if _is_ignored(fpath, root_resolved) or _gitignored(fpath):
                    continue
                is_link = fpath.is_symlink() or os.path.islink(fpath)
                if symlinks_only and not is_link:
                    continue
                rel_f = _display_rel(fpath, root_resolved)
                try:
                    fresolved = fpath.resolve(strict=True)
                except OSError as exc:
                    kind = "symlink nao resolvivel" if is_link else "erro ao resolver arquivo"
                    record_error(f"{rel_f}:1: {kind} ({exc})")
                    continue
                if not fresolved.is_relative_to(root_resolved):
                    if is_link:
                        record_error(f"{rel_f}:1: symlink escapa da raiz do repositorio")
                    else:
                        record_error(f"{rel_f}:1: caminho fora da raiz do repositorio")
                    continue
                if not symlinks_only and fresolved.is_file():
                    collected.append(fresolved)

    if paths:
        for item in paths:
            candidate = item if item.is_absolute() else (root_resolved / item)
            rel_disp = _display_rel(candidate, root_resolved)
            uses_symlink = _path_uses_symlink(candidate, root_resolved)
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                kind = "symlink nao resolvivel" if uses_symlink else "caminho nao resolvivel"
                record_error(f"{rel_disp}:1: {kind} ({exc})")
                continue
            if not resolved.is_relative_to(root_resolved):
                if uses_symlink:
                    record_error(f"{rel_disp}:1: symlink escapa da raiz do repositorio")
                else:
                    record_error(f"{rel_disp}:1: caminho fora da raiz do repositorio")
                continue
            if resolved.is_file():
                if resolved.suffix.lower() in TARGET_SUFFIXES:
                    collected.append(resolved)
            elif resolved.is_dir():
                walk_checked(resolved, use_gitignore=False, symlinks_only=False)
            else:
                record_error(f"{rel_disp}:1: alvo nao e arquivo regular nem diretorio")
        return sorted(dict.fromkeys(collected)), errors

    use_git_inventory = (root_resolved / ".git").exists() or bool(
        os.environ.get(check_secrets.INVENTORY_ENV)
    )
    if use_git_inventory:
        for candidate in sorted(check_secrets.expand_targets([], root_resolved)):
            if candidate.suffix.lower() not in TARGET_SUFFIXES:
                continue
            if _is_ignored(candidate, root_resolved):
                continue
            rel_c = _display_rel(candidate, root_resolved)
            uses_symlink = _path_uses_symlink(candidate, root_resolved)
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                kind = "symlink nao resolvivel" if uses_symlink else "erro ao resolver arquivo"
                record_error(f"{rel_c}:1: {kind} ({exc})")
                continue
            if not resolved.is_relative_to(root_resolved):
                if uses_symlink:
                    record_error(f"{rel_c}:1: symlink escapa da raiz do repositorio")
                else:
                    record_error(f"{rel_c}:1: caminho fora da raiz do repositorio")
                continue
            if resolved.is_file():
                collected.append(resolved)
        walk_checked(root_resolved, use_gitignore=True, symlinks_only=True)
    else:
        walk_checked(root_resolved, use_gitignore=False, symlinks_only=False)

    return sorted(dict.fromkeys(collected)), errors


def _is_final_layer_path(filename: str) -> bool:
    posix = PurePosixPath(filename.replace("\\", "/"))
    parts = [part.lower() for part in posix.parts[:-1] if part not in ("", ".", "..")]
    stem = posix.stem.lower()
    return stem in FINAL_LAYER_SEGMENTS or any(part in FINAL_LAYER_SEGMENTS for part in parts)


def _compute_line_starts(text: str) -> list[int]:
    starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            starts.append(idx + 1)
    return starts


def _line_from_offset(line_starts: list[int], offset: int, line_offset: int) -> int:
    return bisect.bisect_right(line_starts, offset) + line_offset


def _mask_sql(source: str, line_offset: int = 0) -> tuple[str, str, set[int]]:
    """Return `(no_comments, no_strings, allowed_lines)` with identical length and line numbers."""
    n = len(source)
    no_comments: list[str] = []
    no_strings: list[str] = []
    allowed_lines: set[int] = set()
    line = 1 + line_offset
    i = 0

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "-" and nxt == "-":
            comment_start = i
            while i < n and source[i] != "\n":
                no_comments.append(" ")
                no_strings.append(" ")
                i += 1
            if ALLOW_MARKER in source[comment_start:i]:
                allowed_lines.add(line)
            continue

        if ch == "/" and nxt == "*":
            comment_chars: list[str] = []
            no_comments.extend((" ", " "))
            no_strings.extend((" ", " "))
            i += 2
            while i < n:
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    no_comments.extend((" ", " "))
                    no_strings.extend((" ", " "))
                    i += 2
                    break
                cur = source[i]
                if cur == "\n":
                    if ALLOW_MARKER in "".join(comment_chars):
                        allowed_lines.add(line)
                    comment_chars.clear()
                    no_comments.append("\n")
                    no_strings.append("\n")
                    line += 1
                else:
                    comment_chars.append(cur)
                    no_comments.append(" ")
                    no_strings.append(" ")
                i += 1
            if ALLOW_MARKER in "".join(comment_chars):
                allowed_lines.add(line)
            continue

        if ch in ("'", '"'):
            quote = ch
            no_comments.append(ch)
            no_strings.append(" ")
            i += 1
            while i < n:
                cur = source[i]
                no_comments.append(cur)
                no_strings.append("\n" if cur == "\n" else " ")
                if cur == "\n":
                    line += 1
                    i += 1
                    continue
                if cur == "\\" and i + 1 < n:
                    nxt_ch = source[i + 1]
                    no_comments.append(nxt_ch)
                    no_strings.append("\n" if nxt_ch == "\n" else " ")
                    if nxt_ch == "\n":
                        line += 1
                    i += 2
                    continue
                if cur == quote:
                    if i + 1 < n and source[i + 1] == quote:
                        no_comments.append(source[i + 1])
                        no_strings.append(" ")
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue

        no_comments.append(ch)
        no_strings.append(ch)
        if ch == "\n":
            line += 1
        i += 1

    return "".join(no_comments), "".join(no_strings), allowed_lines


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
    return len(text) - 1


def check_sql_source(
    source: str,
    filename: str = "<sql>",
    *,
    line_offset: int = 0,
) -> list[tuple[int, str]]:
    """Inspect SQL text for Spark SQL / Lakeflow / 3VL antipatterns."""
    no_comments, no_strings, allowed_lines = _mask_sql(source, line_offset=line_offset)
    line_starts = _compute_line_starts(no_strings)
    findings: list[tuple[int, str]] = []
    seen_select_star_lines: set[int] = set()

    # Rule 3: input_file_name() in SQL
    for match in SQL_INPUT_FILE_NAME_RE.finditer(no_strings):
        line_no = _line_from_offset(line_starts, match.start(), line_offset)
        if line_no not in allowed_lines:
            findings.append(
                (
                    line_no,
                    "Evite input_file_name() em SQL; use `_metadata.file_path` do Unity Catalog.",
                )
            )

    # Rules 4 & 5: inferSchema / mergeSchema / overwriteSchema in OPTIONS / TBLPROPERTIES / SET
    for block_match in SQL_OPTIONS_BLOCK_RE.finditer(no_strings):
        block_line = _line_from_offset(line_starts, block_match.start(), line_offset)
        open_idx = block_match.end() - 1
        close_idx = _find_matching_paren(no_strings, open_idx)
        raw_slice = no_comments[open_idx : close_idx + 1]
        for kv_match in SQL_OPTION_KV_RE.finditer(raw_slice):
            opt_name = next((g for g in kv_match.groups() if g is not None), "")
            abs_pos = open_idx + kv_match.start()
            line_no = _line_from_offset(line_starts, abs_pos, line_offset)
            if line_no in allowed_lines or block_line in allowed_lines:
                continue
            if opt_name.lower() == "inferschema":
                findings.append(
                    (
                        line_no,
                        "Evite inferSchema=true em SQL; declare schema explicito ou"
                        " cloudFiles.schemaLocation.",
                    )
                )
            else:
                findings.append(
                    (
                        line_no,
                        f"Evite {opt_name}=true em SQL sem contrato explicito;"
                        " prefira schema evolution controlado.",
                    )
                )

    for set_match in SQL_SET_OPTION_RE.finditer(no_comments):
        # Verify the SET keyword itself is outside string literals.
        if no_strings[set_match.start() : set_match.start() + 3].upper() != "SET":
            continue
        opt_name = set_match.group(1)
        line_no = _line_from_offset(line_starts, set_match.start(), line_offset)
        if line_no in allowed_lines:
            continue
        if opt_name.lower() == "inferschema":
            findings.append(
                (
                    line_no,
                    "Evite inferSchema=true em SQL; declare schema explicito.",
                )
            )
        else:
            findings.append(
                (
                    line_no,
                    f"Evite {opt_name}=true em SQL sem contrato explicito.",
                )
            )

    # Rule 6: SELECT * in CREATE VIEW or final layer paths (gold/platinum/views)
    for view_match in SQL_CREATE_VIEW_RE.finditer(no_strings):
        view_line = _line_from_offset(line_starts, view_match.start(), line_offset)
        semi_idx = no_strings.find(";", view_match.end())
        end_idx = len(no_strings) if semi_idx == -1 else semi_idx
        stmt_slice = no_strings[view_match.end() : end_idx]
        for star_match in SQL_SELECT_STAR_RE.finditer(stmt_slice):
            abs_pos = view_match.end() + star_match.start()
            line_no = _line_from_offset(line_starts, abs_pos, line_offset)
            if line_no in allowed_lines or view_line in allowed_lines:
                continue
            if line_no not in seen_select_star_lines:
                seen_select_star_lines.add(line_no)
                findings.append(
                    (
                        line_no,
                        "Evite SELECT * em CREATE VIEW; projete colunas explicitas"
                        " para evitar schema drift silencioso.",
                    )
                )

    if _is_final_layer_path(filename):
        for star_match in SQL_SELECT_STAR_RE.finditer(no_strings):
            line_no = _line_from_offset(line_starts, star_match.start(), line_offset)
            if line_no in allowed_lines or line_no in seen_select_star_lines:
                continue
            seen_select_star_lines.add(line_no)
            findings.append(
                (
                    line_no,
                    "Evite SELECT * em camadas finais (gold/platinum/views);"
                    " projete colunas explicitas.",
                )
            )

    # Rule 7: Lakeflow/DLT EXPECT (...) without ON VIOLATION DROP ROW | FAIL UPDATE
    for expect_match in SQL_EXPECT_RE.finditer(no_strings):
        expect_line = _line_from_offset(line_starts, expect_match.start(), line_offset)
        if expect_line in allowed_lines:
            continue
        open_idx = expect_match.end() - 1
        close_idx = _find_matching_paren(no_strings, open_idx)
        depth = 0
        tail_end = len(no_strings)
        idx = close_idx + 1
        while idx < len(no_strings):
            ch = no_strings[idx]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    tail_end = idx
                    break
                depth -= 1
            elif depth == 0 and (
                ch in (",", ";") or SQL_CLAUSE_STOP_KW_RE.match(no_strings, idx) is not None
            ):
                tail_end = idx
                break
            idx += 1
        trailing = no_strings[close_idx + 1 : tail_end]
        if not SQL_ON_VIOLATION_RE.search(trailing):
            findings.append(
                (
                    expect_line,
                    "EXPECT sem acao bloqueante apenas registra metricas;"
                    " adicione ON VIOLATION DROP ROW ou ON VIOLATION FAIL UPDATE.",
                )
            )

    # Rule 8: SQL SET partitionOverwriteMode = dynamic + REPLACE WHERE
    dynamic_set_lines: list[int] = []
    for set_dyn in SQL_SET_DYNAMIC_RE.finditer(no_strings):
        line_no = _line_from_offset(line_starts, set_dyn.start(), line_offset)
        eol = no_comments.find("\n", set_dyn.end())
        val_slice = no_comments[set_dyn.end() : (len(no_comments) if eol == -1 else eol)]
        if "dynamic" in val_slice.lower() and line_no not in allowed_lines:
            dynamic_set_lines.append(line_no)
    if dynamic_set_lines:
        for rw_match in SQL_REPLACE_WHERE_RE.finditer(no_strings):
            rw_line = _line_from_offset(line_starts, rw_match.start(), line_offset)
            if rw_line not in allowed_lines:
                findings.append(
                    (
                        rw_line,
                        "Conflito Delta: REPLACE WHERE combinado com"
                        " partitionOverwriteMode='dynamic' pode sobrescrever dados fora do filtro.",
                    )
                )

    # Rule 9: NOT IN (SELECT ...) 3VL NULL trap
    for not_in_match in SQL_NOT_IN_SELECT_RE.finditer(no_strings):
        line_no = _line_from_offset(line_starts, not_in_match.start(), line_offset)
        if line_no not in allowed_lines:
            findings.append(
                (
                    line_no,
                    "Evite NOT IN (SELECT ...) por risco de 3VL com NULL;"
                    " prefira NOT EXISTS ou LEFT ANTI JOIN.",
                )
            )

    findings.sort(key=lambda item: (item[0], item[1]))
    return findings


def _preprocess_databricks_py(source: str) -> tuple[str, list[_SqlSegment]]:
    lines = source.splitlines()
    has_dbx_markers = any(
        COMMAND_LINE_RE.match(line) or MAGIC_LINE_RE.match(line) for line in lines
    )
    if not has_dbx_markers:
        return source, []

    sanitized_py_lines: list[str] = []
    sql_segments: list[_SqlSegment] = []
    in_sql = False
    sql_start_line = 0
    sql_lines: list[str] = []

    def flush_sql() -> None:
        nonlocal in_sql, sql_start_line, sql_lines
        if in_sql and sql_lines:
            sql_segments.append(_SqlSegment(start_line=sql_start_line, text="\n".join(sql_lines)))
        in_sql = False
        sql_start_line = 0
        sql_lines = []

    for lineno, line in enumerate(lines, start=1):
        if COMMAND_LINE_RE.match(line):
            flush_sql()
            sanitized_py_lines.append("")
            continue

        magic_match = MAGIC_LINE_RE.match(line)
        if magic_match is not None:
            sanitized_py_lines.append("")
            body = magic_match.group(1) or ""
            stripped_body = body.lstrip()
            sql_prefix = SQL_MAGIC_PREFIX_RE.match(stripped_body)
            if sql_prefix is not None:
                flush_sql()
                in_sql = True
                sql_start_line = lineno
                sql_lines = [sql_prefix.group(1) or ""]
            elif ANY_MAGIC_PREFIX_RE.match(stripped_body) is not None:
                flush_sql()
            elif in_sql:
                sql_lines.append(body)
            continue

        flush_sql()
        sanitized_py_lines.append(line)

    flush_sql()
    return "\n".join(sanitized_py_lines), sql_segments


def _extract_chain(expr: ast.expr) -> tuple[str | None, list[str]]:
    attrs: list[str] = []
    cur: ast.expr = expr
    while True:
        if isinstance(cur, ast.Call):
            cur = cur.func
            continue
        if isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
            continue
        if isinstance(cur, ast.Subscript):
            cur = cur.value
            continue
        if isinstance(cur, ast.Name):
            attrs.reverse()
            return cur.id, attrs
        break
    attrs.reverse()
    return None, attrs


def _looks_like_spark_chain(root_name: str | None, attrs: list[str]) -> bool:
    if root_name is not None:
        lowered = root_name.lower()
        if (
            root_name in SPARK_ROOT_NAMES
            or lowered == "df"
            or lowered.endswith("_df")
            or lowered == "dataframe"
        ):
            return True
    return any(attr in SPARK_CHAIN_METHODS for attr in attrs)


def _is_udf_target(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id == "udf"
    if isinstance(expr, ast.Attribute):
        return expr.attr == "udf"
    return False


def _is_input_file_name_target(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id == "input_file_name"
    if isinstance(expr, ast.Attribute):
        return expr.attr == "input_file_name"
    return False


def _is_true_ast(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Constant):
        if expr.value is True:
            return True
        if isinstance(expr.value, str) and expr.value.strip().lower() == "true":
            return True
    return False


def _const_str(expr: ast.expr) -> str | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


def _normalize_opt_key(raw_key: str) -> str:
    lowered = raw_key.strip().lower()
    if lowered.startswith("delta."):
        return lowered[len("delta.") :]
    return lowered


def _line_allowed(lines: list[str], start_line: int, end_line: int | None) -> bool:
    last = end_line if end_line is not None else start_line
    for idx in range(max(1, start_line) - 1, min(len(lines), last)):
        if ALLOW_MARKER in lines[idx]:
            return True
    return False


def _call_own_span(node: ast.Call) -> tuple[int, int]:
    end = node.end_lineno if node.end_lineno is not None else node.lineno
    if isinstance(node.func, ast.Attribute):
        start = node.func.end_lineno if node.func.end_lineno is not None else node.lineno
        return min(start, end), end
    return node.lineno, end


def _extract_call_options(node: ast.Call) -> list[tuple[str, ast.expr, int]]:
    """Return `(normalized_key, value_expr, lineno)` pairs from `.option`, `.options`, or kwargs."""
    pairs: list[tuple[str, ast.expr, int]] = []
    if isinstance(node.func, ast.Attribute):
        method = node.func.attr
        if method == "option" and len(node.args) >= 2:
            raw_k = _const_str(node.args[0])
            if raw_k is not None:
                pairs.append((_normalize_opt_key(raw_k), node.args[1], node.args[0].lineno))
        elif method == "options" and node.args and isinstance(node.args[0], ast.Dict):
            dict_node = node.args[0]
            for k_node, v_node in zip(dict_node.keys, dict_node.values, strict=False):
                if k_node is not None:
                    raw_k = _const_str(k_node)
                    if raw_k is not None:
                        pairs.append((_normalize_opt_key(raw_k), v_node, k_node.lineno))
    for kw in node.keywords:
        if kw.arg is not None:
            pairs.append((_normalize_opt_key(kw.arg), kw.value, kw.lineno))
    return pairs


def _is_dynamic_partition_overwrite_conf(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr not in ("set", "config"):
        return False
    if len(node.args) < 2:
        return False
    key = _const_str(node.args[0])
    val = _const_str(node.args[1])
    if key is None or val is None:
        return False
    return (
        key.strip().lower() == "spark.sql.sources.partitionoverwritemode"
        and val.strip().lower() == "dynamic"
    )


def _check_python_ast(
    source: str,
    filename: str,
    orig_lines: list[str],
) -> list[tuple[int, str]]:
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        line = exc.lineno or 1
        return [(line, f"SyntaxError ao analisar {filename}: {exc.msg}")]

    findings: list[tuple[int, str]] = []
    seen_udf_lines: set[int] = set()
    inner_chain_calls: set[int] = set()
    all_calls: list[ast.Call] = []
    conf_dynamic_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if _is_udf_target(target) and not _line_allowed(
                    orig_lines, dec.lineno, dec.end_lineno
                ):
                    seen_udf_lines.add(dec.lineno)
                    findings.append(
                        (
                            dec.lineno,
                            "Evite @udf linha-a-linha; use funcoes nativas Spark SQL"
                            " ou @pandas_udf com Arrow.",
                        )
                    )
                elif (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id in ("dlt", "dp")
                    and target.attr in ("expect", "expect_all")
                    and not _line_allowed(orig_lines, dec.lineno, dec.end_lineno)
                ):
                    findings.append(
                        (
                            dec.lineno,
                            f"@{target.value.id}.{target.attr} sem bloqueio apenas registra"
                            " metricas; use expect_or_drop ou expect_or_fail.",
                        )
                    )

        if isinstance(node, ast.Call):
            all_calls.append(node)
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Call):
                inner_chain_calls.add(id(node.func.value))

            call_start, call_end = _call_own_span(node)

            if isinstance(node.func, ast.Attribute):
                method = node.func.attr
                root_name, attrs = _extract_chain(node.func.value)
                has_limit = "limit" in attrs

                if method == "toPandas" and not has_limit:
                    if not _line_allowed(orig_lines, call_start, call_end):
                        findings.append(
                            (
                                call_start,
                                "Evite .toPandas() sem .limit(N) antes da coleta no driver.",
                            )
                        )
                elif (
                    method == "collect"
                    and not has_limit
                    and _looks_like_spark_chain(root_name, attrs)
                    and not _line_allowed(orig_lines, call_start, call_end)
                ):
                    findings.append(
                        (
                            call_start,
                            "Evite .collect() em DataFrame Spark sem .limit(N)"
                            " antes da coleta no driver.",
                        )
                    )
                elif (
                    method == "register"
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "udf"
                    and not _line_allowed(orig_lines, call_start, call_end)
                ):
                    findings.append(
                        (
                            call_start,
                            "Evite spark.udf.register(); prefira expressoes nativas"
                            " SQL ou @pandas_udf.",
                        )
                    )
                elif method == "sql" and node.args:
                    sql_literal = _const_str(node.args[0])
                    if sql_literal is not None and not _line_allowed(
                        orig_lines, call_start, call_end
                    ):
                        sql_offset = node.args[0].lineno - 1
                        findings.extend(
                            check_sql_source(
                                sql_literal,
                                filename=filename,
                                line_offset=sql_offset,
                            )
                        )

            if (
                node.lineno not in seen_udf_lines
                and _is_udf_target(node.func)
                and not _line_allowed(orig_lines, node.lineno, node.end_lineno)
            ):
                findings.append(
                    (
                        node.lineno,
                        "Evite udf() Python pura; use funcoes nativas de"
                        " pyspark.sql.functions ou @pandas_udf.",
                    )
                )

            if _is_input_file_name_target(node.func) and not _line_allowed(
                orig_lines, call_start, call_end
            ):
                findings.append(
                    (
                        call_start,
                        "Evite input_file_name(); use `F.col('_metadata.file_path')`"
                        " do Unity Catalog.",
                    )
                )

            for opt_key, opt_val, opt_line in _extract_call_options(node):
                if _line_allowed(orig_lines, opt_line, opt_line) or _line_allowed(
                    orig_lines, call_start, call_end
                ):
                    continue
                if opt_key == "inferschema" and _is_true_ast(opt_val):
                    findings.append(
                        (
                            opt_line,
                            "Evite inferSchema=True; declare StructType explicito ou"
                            " cloudFiles.schemaLocation.",
                        )
                    )
                elif opt_key in SCHEMA_DRIFT_OPTIONS and _is_true_ast(opt_val):
                    findings.append(
                        (
                            opt_line,
                            f"Evite {opt_key}=True sem contrato explicito;"
                            " prefira schema evolution controlado.",
                        )
                    )

            if _is_dynamic_partition_overwrite_conf(node) and not _line_allowed(
                orig_lines, call_start, call_end
            ):
                conf_dynamic_lines.append(call_start)

    # Rule 8: Delta replaceWhere + partitionOverwriteMode='dynamic' (chain and scope)
    scope_replace_where_lines: list[int] = []
    for tail in all_calls:
        if id(tail) in inner_chain_calls:
            continue
        tail_end = tail.end_lineno if tail.end_lineno is not None else tail.lineno
        tail_allowed = _line_allowed(orig_lines, tail_end, tail_end)

        chain_replace_lines: list[int] = []
        chain_dynamic_lines: list[int] = []
        cur: ast.expr = tail
        while isinstance(cur, ast.Call):
            cur_start, cur_end = _call_own_span(cur)
            cur_allowed = tail_allowed or _line_allowed(orig_lines, cur_start, cur_end)
            for opt_key, opt_val, opt_line in _extract_call_options(cur):
                if cur_allowed or _line_allowed(orig_lines, opt_line, opt_line):
                    continue
                if opt_key == "replacewhere":
                    chain_replace_lines.append(opt_line)
                elif opt_key == "partitionoverwritemode":
                    val_str = _const_str(opt_val)
                    if val_str is not None and val_str.strip().lower() == "dynamic":
                        chain_dynamic_lines.append(opt_line)
            if isinstance(cur.func, ast.Attribute):
                cur = cur.func.value
            else:
                break

        if chain_replace_lines and chain_dynamic_lines:
            findings.append(
                (
                    chain_dynamic_lines[0],
                    "Conflito Delta: replaceWhere e partitionOverwriteMode='dynamic'"
                    " na mesma escrita podem corromper particoes.",
                )
            )
        elif chain_replace_lines:
            scope_replace_where_lines.extend(chain_replace_lines)

    if conf_dynamic_lines and scope_replace_where_lines:
        for rw_line in scope_replace_where_lines:
            findings.append(
                (
                    rw_line,
                    "Conflito Delta: replaceWhere combinado com"
                    " spark.sql.sources.partitionOverwriteMode='dynamic' no mesmo escopo.",
                )
            )

    return findings


def check_source(source: str, filename: str = "<string>") -> list[tuple[int, str]]:
    """Inspect Python (or Databricks notebook source `.py`) for Spark antipatterns."""
    text = source.lstrip("\ufeff")
    orig_lines = text.splitlines()
    py_source, sql_segments = _preprocess_databricks_py(text)

    findings = _check_python_ast(py_source, filename=filename, orig_lines=orig_lines)
    for segment in sql_segments:
        findings.extend(
            check_sql_source(
                segment.text,
                filename=filename,
                line_offset=segment.start_line - 1,
            )
        )

    findings.sort(key=lambda item: (item[0], item[1]))
    return findings


def check_notebook_text(
    text: str,
    filename: str,
    *,
    max_notebook_lines: int = DEFAULT_MAX_NOTEBOOK_LINES,
) -> list[str]:
    """Inspect a Jupyter/Databricks `.ipynb` JSON document (fail-closed on invalid structure)."""
    if max_notebook_lines <= 0:
        raise ValueError("max_notebook_lines must be a positive integer")

    clean_text = text.lstrip("\ufeff")
    try:
        raw_obj = json.loads(clean_text)
    except json.JSONDecodeError as exc:
        return [f"{filename}:cell 1 line 1: JSON invalido em notebook ({exc.msg})"]

    if not isinstance(raw_obj, dict):
        return [f"{filename}:cell 1 line 1: estrutura nbformat invalida (raiz nao e objeto JSON)"]
    doc = cast(dict[str, object], raw_obj)
    raw_nbformat = doc.get("nbformat")
    if raw_nbformat is not None and (
        isinstance(raw_nbformat, bool) or not isinstance(raw_nbformat, int) or raw_nbformat < 1
    ):
        return [f"{filename}:cell 1 line 1: campo nbformat invalido em notebook"]

    raw_cells = doc.get("cells")
    if not isinstance(raw_cells, list):
        return [f"{filename}:cell 1 line 1: estrutura nbformat invalida (ausencia de lista cells)"]

    findings: list[str] = []
    non_empty_code_lines = 0

    for cell_idx, raw_cell in enumerate(cast(list[object], raw_cells), start=1):
        if not isinstance(raw_cell, dict):
            findings.append(f"{filename}:cell {cell_idx} line 1: celula nbformat invalida")
            continue
        cell = cast(dict[str, object], raw_cell)
        if cell.get("cell_type") != "code":
            continue

        outputs = cell.get("outputs")
        if isinstance(outputs, list) and len(cast(list[object], outputs)) > 0:
            findings.append(
                f"{filename}:cell {cell_idx} line 1: celula de codigo contem outputs salvos;"
                " limpe as saidas antes do commit."
            )

        raw_source = cell.get("source", "")
        if isinstance(raw_source, list):
            parts = cast(list[object], raw_source)
            if not all(isinstance(part, str) for part in parts):
                findings.append(
                    f"{filename}:cell {cell_idx} line 1: source de celula contem item nao textual"
                )
                continue
            cell_text = "".join(cast(list[str], parts))
        elif isinstance(raw_source, str):
            cell_text = raw_source
        else:
            findings.append(f"{filename}:cell {cell_idx} line 1: campo source invalido em celula")
            continue

        cell_lines = cell_text.splitlines()
        non_empty_code_lines += sum(1 for ln in cell_lines if ln.strip())

        first_non_empty_idx: int | None = None
        for idx, ln in enumerate(cell_lines):
            if ln.strip():
                first_non_empty_idx = idx
                break

        if first_non_empty_idx is None:
            continue

        first_stripped = cell_lines[first_non_empty_idx].lstrip()
        sql_magic = SQL_MAGIC_PREFIX_RE.match(first_stripped)
        if sql_magic is not None:
            sql_lines = list(cell_lines)
            sql_lines[first_non_empty_idx] = sql_magic.group(1) or ""
            sql_findings = check_sql_source("\n".join(sql_lines), filename=filename)
            for line_no, reason in sql_findings:
                findings.append(f"{filename}:cell {cell_idx} line {line_no}: {reason}")
            continue

        py_magic = PYTHON_MAGIC_PREFIX_RE.match(first_stripped)
        if py_magic is not None:
            py_lines = list(cell_lines)
            py_lines[first_non_empty_idx] = ""
            py_text = "\n".join(py_lines)
        else:
            magic_other = ANY_MAGIC_PREFIX_RE.match(first_stripped)
            if magic_other is not None and magic_other.group(1).lower() in NON_PYTHON_MAGICS:
                continue
            if first_stripped.startswith("%"):
                continue
            py_text = cell_text

        py_findings = check_source(py_text, filename=filename)
        for line_no, reason in py_findings:
            findings.append(f"{filename}:cell {cell_idx} line {line_no}: {reason}")

    if non_empty_code_lines > max_notebook_lines:
        findings.append(
            f"{filename}:cell 1 line 1: notebook excede o limite de {max_notebook_lines} linhas"
            f" de codigo ({non_empty_code_lines}); extraia transformacoes puras"
            " (Functional Core) para modulos src/ via Strangler Fig."
        )

    return findings


def check_paths(
    root: Path,
    paths: Iterable[Path] | None = None,
    *,
    max_notebook_lines: int = DEFAULT_MAX_NOTEBOOK_LINES,
) -> list[str]:
    """Scan `.py`, `.ipynb` and `.sql` files under `root` for Spark antipatterns."""
    import check_secrets

    if max_notebook_lines <= 0:
        raise ValueError("max_notebook_lines must be a positive integer")

    try:
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        return [f"{root.as_posix()}:1: erro ao resolver diretorio raiz ({exc})"]
    if not root_resolved.is_dir():
        return [f"{root.as_posix()}:1: diretorio raiz invalido"]

    targets, messages = _iter_target_files(root_resolved, paths)
    for path in targets:
        suffix = path.suffix.lower()
        try:
            rel = path.resolve().relative_to(root_resolved).as_posix()
        except ValueError:
            rel = path.as_posix()

        try:
            raw_bytes = path.read_bytes()
        except OSError as exc:
            messages.append(f"{rel}:1: erro ao ler arquivo ({exc})")
            continue

        if suffix in (".py", ".sql") and check_secrets.is_binary(
            path, raw_bytes[: check_secrets.BINARY_SNIFF_BYTES]
        ):
            continue

        if suffix == ".ipynb" and b"\x00" in raw_bytes[:8192]:
            messages.append(f"{rel}:cell 1 line 1: conteudo binario invalido em notebook")
            continue

        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.append(f"{rel}:1: codificacao UTF-8 invalida")
            continue

        if suffix == ".py":
            for line_no, reason in check_source(text, filename=rel):
                messages.append(f"{rel}:{line_no}: {reason}")
        elif suffix == ".sql":
            for line_no, reason in check_sql_source(text, filename=rel):
                messages.append(f"{rel}:{line_no}: {reason}")
        elif suffix == ".ipynb":
            messages.extend(check_notebook_text(text, rel, max_notebook_lines=max_notebook_lines))
    return messages


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verifica antipadroes PySpark, Spark SQL e notebooks no repositorio."
    )
    parser.add_argument("paths", nargs="*", type=Path, help="Arquivos ou pastas alvo.")
    parser.add_argument("--root", type=Path, default=None, help="Diretorio raiz do projeto.")
    parser.add_argument(
        "--max-notebook-lines",
        type=int,
        default=DEFAULT_MAX_NOTEBOOK_LINES,
        help="Limite maximo de linhas de codigo por notebook .ipynb (padrao: 250).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.max_notebook_lines <= 0:
        print(
            "[spark-antipatterns] --max-notebook-lines deve ser inteiro positivo (>= 1).",
            file=sys.stderr,
        )
        return 1
    if not _runtime_found():
        print(RUNTIME_MISSING, file=sys.stderr)
        return 1

    root = find_root(args.root)
    violations = check_paths(
        root,
        args.paths or None,
        max_notebook_lines=args.max_notebook_lines,
    )
    if violations:
        for item in violations:
            print(f"[spark-antipatterns] {item}", file=sys.stderr)
        return 1
    print("SPARK ANTIPATTERNS CHECK PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
