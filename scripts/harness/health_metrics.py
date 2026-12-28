"""Read-only Code Gardening health metrics collector (stdlib only, Python >= 3.11).

Collects and emits an LLM01-safe JSON v1.0 report covering:
  - repository metadata and recent activity (with --zero-audit-skip short-circuit),
  - project configuration (.harness/config.toml > harness.toml, zero-config fallback),
  - temporary audit waivers ([[audit.exceptions]], without reason/adr),
  - raw static suppression counts (Python tokenize + AST, JS/TS state-machine lexer),
  - passive architectural boundary exceptions (.importlinter, pyproject.toml, sensor reports),
  - production churn hotspots, reverts, large-file reference (>500 LOC), and sensor violations,
  - gardening branch/header activity and budget compliance,
  - shrink-only baseline check evaluation.
"""

from __future__ import annotations

import argparse
import ast
import configparser
import functools
import io
import json
import os
import re
import statistics
import subprocess
import sys
import tokenize
import tomllib
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NoReturn, cast

import config
import doctor

SCHEMA_VERSION = "1.0"
GIT_TIMEOUT = 15
MAX_SENSOR_REPORT_BYTES = 1_048_576
MAX_SOURCE_FILE_BYTES = 10_485_760
BINARY_SNIFF_BYTES = 8192
LARGE_FILE_THRESHOLD_LOC = 500
SENSOR_REPORT_KEYS = frozenset({"source", "by_rule", "exceptions"})
EXPECTED_ROOT_KEYS = frozenset(
    {
        "schema_version",
        "generated_at_utc",
        "repo",
        "activity",
        "debt_stock",
        "churn_hotspots",
        "structural_health",
        "gardening_activity",
        "baseline_check",
    }
)

SKIP_WALK_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".harness",
        ".agents",
        ".claude",
    }
)

PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
JS_TS_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})

TEST_FILE_PATTERNS: tuple[str, ...] = (
    "tests/**",
    "test/**",
    "**/tests/**",
    "**/test/**",
    "**/__tests__/**",
    "**/*.test.*",
    "**/*.spec.*",
    "**/test_*.py",
    "**/*_test.py",
    "**/test_*.pyi",
    "**/*_test.pyi",
)

PY_NOQA_RE = re.compile(
    r"#\s*(?i:noqa)\b(?:\s*:\s*(?:ALL|[A-Z]{1,8}[0-9]{1,5})(?:\s*,\s*(?:ALL|[A-Z]{1,8}[0-9]{1,5}))*)?"
)
PY_TYPE_IGNORE_RE = re.compile(r"#\s*(?i:type)\s*:\s*(?i:ignore)\b(?:\s*\[[^\]]*\])?")
PYTEST_SUPPRESSION_DECORATORS = frozenset(
    {"pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail"}
)

JS_ESLINT_DISABLE_RE = re.compile(r"\beslint-disable(?:-(?:next-line|line))?(?![A-Za-z0-9_-])")
TS_EXPECT_ERROR_RE = re.compile(r"@ts-expect-error(?![A-Za-z0-9_-])")
TS_IGNORE_RE = re.compile(r"@ts-ignore(?![A-Za-z0-9_-])")

SAFE_WAIVER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_RULE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")
SAFE_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SAFE_BRANCH_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REVERT_SUBJECT_RE = re.compile(r'(?i)^revert(?:\s+"|:|\()')
GARDENING_CONVENTIONAL_RE = re.compile(
    r"^(?:chore|fix|refactor|test|docs|perf)\(gardening\)(?:!)?:"
)
_UNSAFE_SEGMENT_RE = re.compile(r"[^a-z0-9._-]+")
_UNSAFE_NAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UNSAFE_BRANCH_CHARS_RE = re.compile(r"[^A-Za-z0-9._/-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")
_MULTI_SLASH_RE = re.compile(r"/{2,}")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")

GitRunner = Callable[[Path, Sequence[str]], str]


class HealthMetricsError(ValueError):
    """Fail-closed error for invalid configuration, inputs, or identifiers (exit code 2)."""


@dataclass(frozen=True, slots=True)
class SensorReport:
    """Validated static sensor report ingested via --sensor-report."""

    source: str
    by_rule: dict[str, int]
    exceptions: int


@dataclass(frozen=True, slots=True)
class SuppressionCounts:
    """Raw integer counts across the six closed suppression directive kinds."""

    py_noqa: int = 0
    py_type_ignore: int = 0
    py_pytest_skip_xfail: int = 0
    js_eslint_disable: int = 0
    ts_expect_error: int = 0
    ts_ignore: int = 0

    @property
    def total(self) -> int:
        return (
            self.py_noqa
            + self.py_type_ignore
            + self.py_pytest_skip_xfail
            + self.js_eslint_disable
            + self.ts_expect_error
            + self.ts_ignore
        )

    def by_kind(self) -> dict[str, int]:
        return {
            "py_noqa": self.py_noqa,
            "py_type_ignore": self.py_type_ignore,
            "py_pytest_skip_xfail": self.py_pytest_skip_xfail,
            "js_eslint_disable": self.js_eslint_disable,
            "ts_expect_error": self.ts_expect_error,
            "ts_ignore": self.ts_ignore,
        }

    def add(self, other: SuppressionCounts) -> SuppressionCounts:
        return SuppressionCounts(
            py_noqa=self.py_noqa + other.py_noqa,
            py_type_ignore=self.py_type_ignore + other.py_type_ignore,
            py_pytest_skip_xfail=self.py_pytest_skip_xfail + other.py_pytest_skip_xfail,
            js_eslint_disable=self.js_eslint_disable + other.js_eslint_disable,
            ts_expect_error=self.ts_expect_error + other.ts_expect_error,
            ts_ignore=self.ts_ignore + other.ts_ignore,
        )


@dataclass(frozen=True, slots=True)
class SuppressionSummary:
    """Aggregated suppression counts, per-file totals, and production LOC map."""

    counts: SuppressionCounts
    prod_files_with_suppressions: int
    test_files_with_suppressions: int
    per_file_counts: dict[str, int]
    prod_files_loc: dict[str, int]


@dataclass(frozen=True, slots=True)
class BoundaryExceptions:
    """Aggregated passive architectural boundary exceptions."""

    configured: bool
    total: int
    by_rule: dict[str, int]


def _has_unsafe_unicode(value: str) -> bool:
    return any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in value)


def _sanitize_error(exc: Exception) -> str:
    cleaned = "".join(" " if unicodedata.category(ch) in {"Cc", "Cf"} else ch for ch in str(exc))
    compact = " ".join(cleaned.split())
    return compact[:200] if len(compact) > 200 else compact


def _sanitize_rule_segment(raw: str) -> str:
    lowered = _CTRL_CHARS_RE.sub("", raw).strip().lower()
    cleaned = _UNSAFE_SEGMENT_RE.sub("-", lowered).strip(".-_")
    if not cleaned:
        return "contract"
    return cleaned[:48].rstrip(".-_") or "contract"


def _normalize_rel_posix(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


@dataclass(frozen=True, slots=True)
class _GlobToken:
    """Single compiled glob token for polynomial-time DP matching (zero regex/ReDoS)."""

    kind: str
    literal: str = ""
    negated: bool = False
    ranges: tuple[tuple[int, int], ...] = ()


def _parse_char_class(body: str) -> tuple[bool, tuple[tuple[int, int], ...]]:
    if not body:
        return False, ()
    negated = body[0] in ("!", "^")
    content = body[1:] if negated else body
    if not content:
        return False, ()
    ranges: list[tuple[int, int]] = []
    idx = 0
    length = len(content)
    while idx < length:
        if idx + 2 < length and content[idx + 1] == "-":
            lo = ord(content[idx])
            hi = ord(content[idx + 2])
            if lo <= hi:
                ranges.append((lo, hi))
            idx += 3
        else:
            code = ord(content[idx])
            ranges.append((code, code))
            idx += 1
    return negated, tuple(ranges)


@functools.lru_cache(maxsize=512)
def _compile_glob(pattern: str) -> tuple[_GlobToken, ...]:
    norm = _normalize_rel_posix(pattern)
    if norm.endswith("/"):
        norm = norm + "**"
    tokens: list[_GlobToken] = []
    idx = 0
    length = len(norm)
    while idx < length:
        if norm[idx : idx + 3] == "**/":
            if not tokens or tokens[-1].kind not in ("STARSTAR_SLASH", "STARSTAR"):
                tokens.append(_GlobToken("STARSTAR_SLASH"))
            idx += 3
            continue
        if norm[idx : idx + 2] == "**":
            if tokens and tokens[-1].kind == "STARSTAR_SLASH":
                tokens[-1] = _GlobToken("STARSTAR")
            elif not tokens or tokens[-1].kind != "STARSTAR":
                tokens.append(_GlobToken("STARSTAR"))
            idx += 2
            continue
        ch = norm[idx]
        if ch == "*":
            if not tokens or tokens[-1].kind != "STAR":
                tokens.append(_GlobToken("STAR"))
            idx += 1
            continue
        if ch == "?":
            tokens.append(_GlobToken("QMARK"))
            idx += 1
            continue
        if ch == "[":
            end = norm.find("]", idx + 1)
            if end != -1:
                negated, ranges = _parse_char_class(norm[idx + 1 : end])
                tokens.append(_GlobToken("CLASS", negated=negated, ranges=ranges))
                idx = end + 1
                continue
        tokens.append(_GlobToken("LIT", literal=ch))
        idx += 1
    return tuple(tokens)


def _match_glob(norm_path: str, pattern: str) -> bool:
    tokens = _compile_glob(pattern)
    n = len(norm_path)
    dp = [False] * (n + 1)
    dp[0] = True
    for token in tokens:
        nxt = [False] * (n + 1)
        kind = token.kind
        if kind == "LIT":
            lit = token.literal
            for j in range(n):
                if dp[j] and norm_path[j] == lit:
                    nxt[j + 1] = True
        elif kind == "QMARK":
            for j in range(n):
                if dp[j] and norm_path[j] != "/":
                    nxt[j + 1] = True
        elif kind == "CLASS":
            if token.ranges:
                neg = token.negated
                ranges = token.ranges
                for j in range(n):
                    if dp[j]:
                        ch = norm_path[j]
                        code = ord(ch)
                        hit = any(lo <= code <= hi for lo, hi in ranges)
                        if (ch != "/" and not hit) if neg else hit:
                            nxt[j + 1] = True
        elif kind == "STAR":
            for j in range(n + 1):
                if dp[j] or (j > 0 and nxt[j - 1] and norm_path[j - 1] != "/"):
                    nxt[j] = True
        elif kind == "STARSTAR":
            seen = False
            for j in range(n + 1):
                if dp[j]:
                    seen = True
                if seen:
                    nxt[j] = True
        else:  # STARSTAR_SLASH
            seen = False
            for j in range(n + 1):
                if dp[j]:
                    nxt[j] = True
                if seen and j > 0 and norm_path[j - 1] == "/":
                    nxt[j] = True
                if dp[j]:
                    seen = True
        if not any(nxt):
            return False
        dp = nxt
    return dp[n]


def _matches_any_glob(rel_path: str, patterns: Sequence[str]) -> bool:
    norm = _normalize_rel_posix(rel_path)
    return any(_match_glob(norm, pattern) for pattern in patterns)


def is_test_file(rel_path: str) -> bool:
    """Return True when `rel_path` matches a standard test file path pattern."""
    return _matches_any_glob(rel_path, TEST_FILE_PATTERNS)


def is_prod_file(rel_path: str, gardening: config.GardeningSettings) -> bool:
    """Return True when `rel_path` is classified as production code.

    `gardening.prod_exclude` is always added on top of `config.DEFAULT_PROD_EXCLUDE` (D6).
    """
    norm = _normalize_rel_posix(rel_path)
    if not norm:
        return False
    if _matches_any_glob(norm, config.DEFAULT_PROD_EXCLUDE):
        return False
    if gardening.prod_exclude and _matches_any_glob(norm, gardening.prod_exclude):
        return False
    return not (gardening.prod_include and not _matches_any_glob(norm, gardening.prod_include))


def _config_label(target: Path, repo_root: Path) -> str:
    try:
        return target.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return target.name


def load_project_config(
    repo_root: Path,
    config_path: Path | None = None,
) -> tuple[config.HarnessConfig | None, str]:
    """Load project configuration reusing `config.py` without requiring `core.toml`.

    Precedence when `config_path` is omitted: `.harness/config.toml` > `harness.toml`.
    Returns `(None, "")` in zero-config mode when neither file exists.
    """
    if config_path is not None:
        target = config_path if config_path.is_absolute() else repo_root / config_path
        resolved = config.resolve_config_path(repo_root, explicit=target)
        label = _config_label(resolved, repo_root)
        if not resolved.is_file():
            raise HealthMetricsError(f"invalid config ({label}): file does not exist")
    else:
        repo_resolved = repo_root.resolve()
        dotdir_cfg = repo_root / config.DOTDIR_LAYOUT.config_rel
        legacy_cfg = repo_root / config.SOURCE_LAYOUT.config_rel
        if dotdir_cfg.exists() or dotdir_cfg.is_symlink():
            resolved = dotdir_cfg
        elif legacy_cfg.exists() or legacy_cfg.is_symlink():
            resolved = legacy_cfg
        else:
            return None, ""
        label = _config_label(resolved, repo_root)
        if not _is_safe_regular_file(resolved, repo_resolved):
            raise HealthMetricsError(
                f"invalid config ({label}): must be a regular file inside repository root"
            )

    try:
        raw_text = resolved.read_text(encoding="utf-8-sig")
        data = tomllib.loads(raw_text)
        parsed = config.parse(data, config_label=label)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, config.ConfigError) as exc:
        raise HealthMetricsError(f"invalid config ({label}): {_sanitize_error(exc)}") from exc
    return parsed, label


def collect_waivers(
    exceptions: Sequence[config.AuditException],
    today_utc: date,
) -> dict[str, object]:
    """Build LLM01-safe `debt_stock.waivers` stock from validated `[[audit.exceptions]]`.

    Validity is inclusive on the expiry date (`days_remaining == 0` is not expired).
    Free-text `reason` and `adr` fields are intentionally never emitted.
    """
    items: list[dict[str, object]] = []
    expired = 0
    expiring_within_14d = 0
    min_days: int | None = None

    for exc in exceptions:
        if SAFE_WAIVER_ID_RE.fullmatch(exc.id) is None:
            raise HealthMetricsError("invalid waiver id in configuration")
        if exc.package and config.AUDIT_PACKAGE_RE.fullmatch(exc.package) is None:
            raise HealthMetricsError("invalid waiver package in configuration")

        days_remaining = (exc.expires_at - today_utc).days
        if days_remaining < 0:
            expired += 1
        elif days_remaining <= 14:
            expiring_within_14d += 1

        if min_days is None or days_remaining < min_days:
            min_days = days_remaining

        items.append(
            {
                "id": exc.id,
                "package": exc.package,
                "expires_at": exc.expires_at.isoformat(),
                "days_remaining": days_remaining,
                "only_when_unfixed": exc.only_when_unfixed,
            }
        )

    items.sort(key=lambda item: (cast(int, item["days_remaining"]), cast(str, item["id"])))
    return {
        "total": len(items),
        "expired": expired,
        "expiring_within_14d": expiring_within_14d,
        "min_days_to_expiry": min_days,
        "items": items,
    }


def _dotted_name(node: ast.expr) -> str:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return ""
    parts.append(current.id)
    return ".".join(reversed(parts))


class _PytestSuppressionVisitor(ast.NodeVisitor):
    """Count pytest skip/skipif/xfail decorators resolving import aliases."""

    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}
        self.count = 0

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            self.aliases[local] = alias.name if alias.asname else local
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        for alias in node.names:
            full = f"{module}.{alias.name}" if module else alias.name
            self.aliases[alias.asname or alias.name] = full
        self.generic_visit(node)

    def _resolve_decorator(self, dec: ast.expr) -> str:
        target = dec.func if isinstance(dec, ast.Call) else dec
        dotted = _dotted_name(target)
        if not dotted:
            return ""
        head, _, rest = dotted.partition(".")
        return self.aliases.get(head, head) + (f".{rest}" if rest else "")

    def _count_decorators(self, decorators: Sequence[ast.expr]) -> None:
        for dec in decorators:
            if self._resolve_decorator(dec) in PYTEST_SUPPRESSION_DECORATORS:
                self.count += 1

    def _visit_scoped(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self._count_decorators(node.decorator_list)
        saved = dict(self.aliases)
        self.generic_visit(node)
        self.aliases = saved

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scoped(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scoped(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scoped(node)


def count_python_suppressions(source: str, rel_path: str = "<memory>") -> SuppressionCounts:
    """Count Python suppressions using `tokenize.COMMENT` and `ast` decorator resolution."""
    py_noqa = 0
    py_type_ignore = 0
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type != tokenize.COMMENT:
                continue
            if PY_NOQA_RE.search(token.string):
                py_noqa += 1
            if PY_TYPE_IGNORE_RE.search(token.string):
                py_type_ignore += 1
    except (tokenize.TokenError, IndentationError):
        pass

    py_pytest_skip_xfail = 0
    try:
        tree = ast.parse(source, filename=rel_path)
    except (SyntaxError, ValueError):
        tree = None
    if tree is not None:
        visitor = _PytestSuppressionVisitor()
        visitor.visit(tree)
        py_pytest_skip_xfail = visitor.count

    return SuppressionCounts(
        py_noqa=py_noqa,
        py_type_ignore=py_type_ignore,
        py_pytest_skip_xfail=py_pytest_skip_xfail,
    )


def _count_js_ts_comment_directives(comment: str) -> tuple[int, int, int]:
    return (
        len(JS_ESLINT_DISABLE_RE.findall(comment)),
        len(TS_EXPECT_ERROR_RE.findall(comment)),
        len(TS_IGNORE_RE.findall(comment)),
    )


def count_js_ts_suppressions(source: str) -> SuppressionCounts:
    """Count JS/TS comment suppression directives with a stdlib-only lexer.

    Ignores single-quoted strings, double-quoted strings, and template literals
    including backslash escapes and nested `${...}` interpolations.
    """
    eslint = 0
    ts_expect = 0
    ts_ignore = 0

    state = "code"
    template_depths: list[int] = []
    comment_chars: list[str] = []
    idx = 0
    length = len(source)

    def _flush_comment() -> None:
        nonlocal eslint, ts_expect, ts_ignore
        if not comment_chars:
            return
        de, dte, dti = _count_js_ts_comment_directives("".join(comment_chars))
        eslint += de
        ts_expect += dte
        ts_ignore += dti
        comment_chars.clear()

    while idx < length:
        ch = source[idx]
        nxt = source[idx + 1] if idx + 1 < length else ""

        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                idx += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                idx += 2
                continue
            if ch == "'":
                state = "single"
                idx += 1
                continue
            if ch == '"':
                state = "double"
                idx += 1
                continue
            if ch == "`":
                state = "template"
                idx += 1
                continue
            if ch == "{" and template_depths:
                template_depths[-1] += 1
                idx += 1
                continue
            if ch == "}" and template_depths:
                if template_depths[-1] == 0:
                    template_depths.pop()
                    state = "template"
                else:
                    template_depths[-1] -= 1
                idx += 1
                continue
            idx += 1
            continue

        if state == "line_comment":
            if ch == "\n":
                _flush_comment()
                state = "code"
            else:
                comment_chars.append(ch)
            idx += 1
            continue

        if state == "block_comment":
            if ch == "*" and nxt == "/":
                _flush_comment()
                state = "code"
                idx += 2
            else:
                comment_chars.append(ch)
                idx += 1
            continue

        if state == "single":
            if ch == "\\":
                idx += 2
                continue
            if ch == "'":
                state = "code"
            idx += 1
            continue

        if state == "double":
            if ch == "\\":
                idx += 2
                continue
            if ch == '"':
                state = "code"
            idx += 1
            continue

        # state == "template"
        if ch == "\\":
            idx += 2
            continue
        if ch == "`":
            state = "code"
            idx += 1
            continue
        if ch == "$" and nxt == "{":
            template_depths.append(0)
            state = "code"
            idx += 2
            continue
        idx += 1

    if state in ("line_comment", "block_comment"):
        _flush_comment()

    return SuppressionCounts(
        js_eslint_disable=eslint,
        ts_expect_error=ts_expect,
        ts_ignore=ts_ignore,
    )


def _count_loc(source: str) -> int:
    return len(source.splitlines())


def _is_safe_regular_file(path: Path, repo_resolved: Path) -> bool:
    try:
        resolved = path.resolve()
        return resolved.is_relative_to(repo_resolved) and resolved.is_file()
    except OSError:
        return False


def _read_text_file_bounded(path: Path) -> str | None:
    """Read a regular non-binary text file up to MAX_SOURCE_FILE_BYTES (UTF-8)."""
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_SOURCE_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_SOURCE_FILE_BYTES:
        return None
    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return None
    return raw.decode("utf-8-sig", errors="replace")


def collect_suppressions(
    repo_root: Path,
    gardening: config.GardeningSettings,
) -> SuppressionSummary:
    """Walk `repo_root` read-only and aggregate raw suppression counts and prod LOC."""
    repo_resolved = repo_root.resolve()
    total = SuppressionCounts()
    prod_files_with_suppressions = 0
    test_files_with_suppressions = 0
    per_file_counts: dict[str, int] = {}
    prod_files_loc: dict[str, int] = {}

    for dirpath_str, dirnames, filenames in os.walk(repo_root, followlinks=False):
        dirpath = Path(dirpath_str)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in SKIP_WALK_DIRS and not (dirpath / name / ".git").exists()
        )
        for name in sorted(filenames):
            file_path = dirpath / name
            rel = file_path.relative_to(repo_root).as_posix()
            if not _is_safe_rel_posix(rel):
                continue

            suffix = file_path.suffix.lower()
            is_suppression_lang = suffix in PYTHON_SUFFIXES or suffix in JS_TS_SUFFIXES
            is_prod = is_prod_file(rel, gardening)
            if not is_prod and not is_suppression_lang:
                continue
            if not _is_safe_regular_file(file_path, repo_resolved):
                continue

            source = _read_text_file_bounded(file_path)
            if source is None:
                continue

            if is_prod:
                prod_files_loc[rel] = _count_loc(source)

            if is_suppression_lang:
                if suffix in PYTHON_SUFFIXES:
                    counts = count_python_suppressions(source, rel)
                else:
                    counts = count_js_ts_suppressions(source)

                total = total.add(counts)
                is_test = is_test_file(rel)
                if counts.total > 0:
                    per_file_counts[rel] = counts.total
                    if is_test:
                        test_files_with_suppressions += 1
                    elif is_prod:
                        prod_files_with_suppressions += 1

    return SuppressionSummary(
        counts=total,
        prod_files_with_suppressions=prod_files_with_suppressions,
        test_files_with_suppressions=test_files_with_suppressions,
        per_file_counts=dict(sorted(per_file_counts.items())),
        prod_files_loc=dict(sorted(prod_files_loc.items())),
    )


def _count_ignore_entries_str(raw: str) -> int:
    count = 0
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        count += 1
    return count


def _read_importlinter_ini(repo_root: Path, repo_resolved: Path) -> tuple[bool, dict[str, int]]:
    path = repo_root / ".importlinter"
    if not _is_safe_regular_file(path, repo_resolved):
        return False, {}
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, configparser.Error):
        return False, {}

    sections = parser.sections()
    if not any(sec == "importlinter" or sec.startswith("importlinter:") for sec in sections):
        return False, {}

    counts: dict[str, int] = {}
    prefix = "importlinter:contract:"
    for section in sections:
        if not section.startswith(prefix):
            continue
        raw_id = section.removeprefix(prefix).strip()
        safe_id = _sanitize_rule_segment(raw_id)
        if not parser.has_option(section, "ignore_imports"):
            continue
        entry_count = _count_ignore_entries_str(parser.get(section, "ignore_imports"))
        if entry_count > 0:
            key = f"importlinter:{safe_id}"
            counts[key] = counts.get(key, 0) + entry_count
    return True, counts


def _read_pyproject_importlinter(
    repo_root: Path, repo_resolved: Path
) -> tuple[bool, dict[str, int]]:
    path = repo_root / "pyproject.toml"
    if not _is_safe_regular_file(path, repo_resolved):
        return False, {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False, {}

    tool = data.get("tool")
    if not isinstance(tool, dict):
        return False, {}
    linter = cast(dict[str, object], tool).get("importlinter")
    if not isinstance(linter, dict):
        return False, {}

    counts: dict[str, int] = {}
    contracts = cast(dict[str, object], linter).get("contracts")
    if isinstance(contracts, list):
        for idx, raw_contract in enumerate(cast(list[object], contracts)):
            if not isinstance(raw_contract, dict):
                continue
            contract = cast(dict[str, object], raw_contract)
            raw_id = contract.get("id") or contract.get("name") or f"contract-{idx}"
            safe_id = _sanitize_rule_segment(raw_id if isinstance(raw_id, str) else str(idx))
            raw_ignore = contract.get("ignore_imports")
            entry_count = 0
            if isinstance(raw_ignore, str):
                entry_count = _count_ignore_entries_str(raw_ignore)
            elif isinstance(raw_ignore, list):
                for item in cast(list[object], raw_ignore):
                    if isinstance(item, str):
                        entry_count += _count_ignore_entries_str(item)
            if entry_count > 0:
                key = f"importlinter:{safe_id}"
                counts[key] = counts.get(key, 0) + entry_count
    return True, counts


def collect_boundary_exceptions(
    repo_root: Path,
    reports: Sequence[SensorReport] = (),
) -> BoundaryExceptions:
    """Collect architectural boundary exceptions passively without executing external tools.

    Combines `.importlinter`, `pyproject.toml` (`[tool.importlinter]`), and
    `SensorReport.exceptions` values.
    """
    repo_resolved = repo_root.resolve()
    by_rule: dict[str, int] = {}
    configured = False

    ini_configured, ini_counts = _read_importlinter_ini(repo_root, repo_resolved)
    if ini_configured:
        configured = True
        for key, count in ini_counts.items():
            by_rule[key] = by_rule.get(key, 0) + count

    toml_configured, toml_counts = _read_pyproject_importlinter(repo_root, repo_resolved)
    if toml_configured:
        configured = True
        for key, count in toml_counts.items():
            by_rule[key] = by_rule.get(key, 0) + count

    for report in reports:
        if SAFE_SOURCE_ID_RE.fullmatch(report.source) is None:
            raise HealthMetricsError("invalid sensor report source identifier")
        if report.exceptions > 0:
            configured = True
            key = f"report:{report.source}"
            by_rule[key] = by_rule.get(key, 0) + report.exceptions

    sorted_by_rule = dict(sorted(by_rule.items()))
    return BoundaryExceptions(
        configured=configured,
        total=sum(sorted_by_rule.values()),
        by_rule=sorted_by_rule,
    )


def _is_strict_non_neg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _sanitize_repo_name(raw: str) -> str:
    cleaned = _CTRL_CHARS_RE.sub("", raw).strip()
    cleaned = _UNSAFE_NAME_CHARS_RE.sub("-", cleaned)
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip(".-_")
    if not cleaned:
        return "repo"
    if not cleaned[0].isalnum():
        cleaned = "r-" + cleaned
    truncated = cleaned[:128].rstrip(".-_")
    if not truncated or SAFE_REPO_NAME_RE.fullmatch(truncated) is None:
        return "repo"
    return truncated


def _sanitize_branch_name(raw: str) -> str:
    cleaned = _CTRL_CHARS_RE.sub("", raw).strip()
    if cleaned == "HEAD" or not cleaned:
        return "HEAD"
    cleaned = cleaned.replace("\\", "/")
    cleaned = _UNSAFE_BRANCH_CHARS_RE.sub("-", cleaned)
    cleaned = cleaned.replace("..", "-")
    cleaned = _MULTI_SLASH_RE.sub("/", cleaned)
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip(".-_/")
    if not cleaned:
        return "HEAD"
    if not cleaned[0].isalnum():
        cleaned = "b-" + cleaned
    truncated = cleaned[:128].rstrip(".-_/")
    if (
        not truncated
        or ".." in truncated
        or "//" in truncated
        or SAFE_BRANCH_REF_RE.fullmatch(truncated) is None
    ):
        return "HEAD"
    return truncated


def _is_safe_rel_posix(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path:
        return False
    if _CTRL_CHARS_RE.search(path) is not None or _has_unsafe_unicode(path):
        return False
    if len(path) >= 2 and path[1] == ":" and path[0].isalpha():
        return False
    return ".." not in path.split("/")


def parse_sensor_report(path: Path) -> SensorReport:
    """Validate and parse a closed-schema JSON sensor report (<= 1 MiB, UTF-8)."""
    label = _sanitize_repo_name(path.name)
    if not path.is_file():
        raise HealthMetricsError(f"invalid sensor report ({label}): file does not exist")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise HealthMetricsError(
            f"invalid sensor report ({label}): {_sanitize_error(exc)}"
        ) from exc
    if size > MAX_SENSOR_REPORT_BYTES:
        raise HealthMetricsError(f"invalid sensor report ({label}): exceeds 1 MiB limit")
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(MAX_SENSOR_REPORT_BYTES + 1)
    except OSError as exc:
        raise HealthMetricsError(
            f"invalid sensor report ({label}): {_sanitize_error(exc)}"
        ) from exc
    if len(raw_bytes) > MAX_SENSOR_REPORT_BYTES:
        raise HealthMetricsError(f"invalid sensor report ({label}): exceeds 1 MiB limit")
    try:
        raw_text = raw_bytes.decode("utf-8")
        data_obj: object = json.loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HealthMetricsError(
            f"invalid sensor report ({label}): malformed UTF-8 or JSON"
        ) from exc

    if not isinstance(data_obj, dict):
        raise HealthMetricsError(f"invalid sensor report ({label}): root must be an object")
    data = cast(dict[str, object], data_obj)
    if frozenset(data.keys()) != SENSOR_REPORT_KEYS:
        raise HealthMetricsError(
            f"invalid sensor report ({label}): keys must be exactly source, by_rule, exceptions"
        )

    source = data["source"]
    if not isinstance(source, str) or SAFE_SOURCE_ID_RE.fullmatch(source) is None:
        raise HealthMetricsError(f"invalid sensor report ({label}): invalid source identifier")

    raw_by_rule = data["by_rule"]
    if not isinstance(raw_by_rule, dict):
        raise HealthMetricsError(f"invalid sensor report ({label}): by_rule must be an object")
    by_rule: dict[str, int] = {}
    for rule_id, count in cast(dict[object, object], raw_by_rule).items():
        if not isinstance(rule_id, str) or SAFE_RULE_ID_RE.fullmatch(rule_id) is None:
            raise HealthMetricsError(f"invalid sensor report ({label}): invalid rule identifier")
        if not _is_strict_non_neg_int(count):
            raise HealthMetricsError(
                f"invalid sensor report ({label}): by_rule counts must be non-negative integers"
            )
        by_rule[rule_id] = cast(int, count)

    exceptions = data["exceptions"]
    if not _is_strict_non_neg_int(exceptions):
        raise HealthMetricsError(
            f"invalid sensor report ({label}): exceptions must be a non-negative integer"
        )

    return SensorReport(
        source=source,
        by_rule=dict(sorted(by_rule.items())),
        exceptions=cast(int, exceptions),
    )


def _load_sensor_reports(paths: Sequence[Path], repo_root: Path) -> list[SensorReport]:
    reports: list[SensorReport] = []
    seen_sources: set[str] = set()
    for raw_path in paths:
        target = raw_path if raw_path.is_absolute() else repo_root / raw_path
        report = parse_sensor_report(target)
        if report.source in seen_sources:
            raise HealthMetricsError(f"invalid sensor report (duplicate source: {report.source})")
        seen_sources.add(report.source)
        reports.append(report)
    return reports


def _run_git(repo_root: Path, args: Sequence[str]) -> str:
    """Execute git with fixed argv prefix, shell=False, timeout, and sanitized errors."""
    cmd = [
        "git",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.quotepath=false",
        "-c",
        "diff.external=",
        "-C",
        str(repo_root),
    ]
    cmd.extend(args)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HealthMetricsError("git command failed (timeout)") from exc
    except OSError as exc:
        raise HealthMetricsError(f"git command failed ({type(exc).__name__})") from exc
    if proc.returncode != 0:
        raise HealthMetricsError(f"git command failed (exit {proc.returncode})")
    return proc.stdout


def _git_call(git_runner: GitRunner, repo_root: Path, args: Sequence[str]) -> str:
    try:
        return git_runner(repo_root, args)
    except HealthMetricsError:
        raise
    except subprocess.TimeoutExpired as exc:
        raise HealthMetricsError("git command failed (timeout)") from exc
    except OSError as exc:
        raise HealthMetricsError(f"git command failed ({type(exc).__name__})") from exc


@dataclass(frozen=True, slots=True)
class _NumstatFile:
    path: str
    added: int
    deleted: int
    is_binary: bool


@dataclass(frozen=True, slots=True)
class _ParsedCommit:
    sha: str
    subject: str
    files: tuple[_NumstatFile, ...]


def _parse_numstat_lines(lines: Sequence[str]) -> tuple[_NumstatFile, ...]:
    files: list[_NumstatFile] = []
    for stat_line in lines:
        if not stat_line:
            continue
        parts = stat_line.split("\t", 2)
        if len(parts) != 3:
            continue
        added_s, deleted_s, rel_path = parts
        if not _is_safe_rel_posix(rel_path):
            continue
        is_binary = added_s == "-" and deleted_s == "-"
        added = 0 if added_s == "-" else _parse_non_neg_int_or_zero(added_s)
        deleted = 0 if deleted_s == "-" else _parse_non_neg_int_or_zero(deleted_s)
        files.append(_NumstatFile(path=rel_path, added=added, deleted=deleted, is_binary=is_binary))
    return tuple(files)


def _parse_git_log_numstat(raw: str) -> list[_ParsedCommit]:
    commits: list[_ParsedCommit] = []
    for record in raw.split("\x1e"):
        if not record:
            continue
        lines = record.splitlines()
        if not lines:
            continue
        header = lines[0]
        sha_raw, sep, subject = header.partition("\x1f")
        if not sep:
            continue
        sha = sha_raw.strip().lower()
        if COMMIT_SHA_RE.fullmatch(sha) is None:
            continue
        commits.append(
            _ParsedCommit(sha=sha, subject=subject, files=_parse_numstat_lines(lines[1:]))
        )
    return commits


def _parse_non_neg_int_or_zero(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        return 0
    return val if val >= 0 else 0


def _collect_repo_meta(repo_root: Path, git_runner: GitRunner) -> tuple[dict[str, object], str]:
    inside = _git_call(git_runner, repo_root, ["rev-parse", "--is-inside-work-tree"]).strip()
    if inside != "true":
        raise HealthMetricsError("not a valid git repository")

    head_sha = _git_call(git_runner, repo_root, ["rev-parse", "HEAD"]).strip().lower()
    if COMMIT_SHA_RE.fullmatch(head_sha) is None:
        raise HealthMetricsError("git repository has no valid HEAD")

    branch_raw = _git_call(git_runner, repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    branch = _sanitize_branch_name(branch_raw)
    is_dirty = bool(_git_call(git_runner, repo_root, ["status", "--porcelain"]).strip())
    shallow_raw = _git_call(git_runner, repo_root, ["rev-parse", "--is-shallow-repository"]).strip()
    shallow_clone = shallow_raw.lower() == "true"

    repo_obj: dict[str, object] = {
        "name": _sanitize_repo_name(repo_root.resolve().name),
        "head_sha": head_sha,
        "branch": branch,
        "is_dirty": is_dirty,
        "shallow_clone": shallow_clone,
        "kit_version": doctor.KIT_VERSION,
    }
    return repo_obj, branch


def _count_commits_since(repo_root: Path, cutoff_iso: str, git_runner: GitRunner) -> int:
    raw = _git_call(
        git_runner,
        repo_root,
        ["rev-list", "--count", f"--since={cutoff_iso}", "HEAD"],
    ).strip()
    if not raw:
        return 0
    try:
        count = int(raw)
    except ValueError as exc:
        raise HealthMetricsError("git command failed (invalid commit count)") from exc
    if count < 0:
        raise HealthMetricsError("git command failed (negative commit count)")
    return count


def _empty_suppressions_by_kind() -> dict[str, int]:
    return SuppressionCounts().by_kind()


def _build_zero_audit_skip_payload(
    *,
    generated_at_utc: str,
    repo_obj: dict[str, object],
    gardening: config.GardeningSettings,
) -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": generated_at_utc,
        "repo": repo_obj,
        "activity": {
            "zero_audit_days": gardening.zero_audit_days,
            "commits_in_zero_audit_window": 0,
            "zero_audit_skip": True,
            "window_days": gardening.window_days,
            "prod_commits_in_window": 0,
        },
        "debt_stock": {
            "waivers": {
                "total": 0,
                "expired": 0,
                "expiring_within_14d": 0,
                "min_days_to_expiry": None,
                "items": [],
            },
            "suppressions": {
                "total": 0,
                "by_kind": _empty_suppressions_by_kind(),
                "prod_files_with_suppressions": 0,
                "test_files_with_suppressions": 0,
            },
            "boundary_exceptions": {
                "configured": False,
                "total": 0,
                "by_rule": {},
            },
        },
        "churn_hotspots": {
            "prod_files_scanned": 0,
            "prod_files_changed_in_window": 0,
            "reverts_in_window": 0,
            "hotspots": [],
        },
        "structural_health": {
            "large_files_reference": {
                "threshold_loc": LARGE_FILE_THRESHOLD_LOC,
                "count": 0,
                "paths_over_threshold": [],
            },
            "sensor_violations": {
                "sources": [],
                "total": 0,
                "by_rule": {},
            },
        },
        "gardening_activity": {
            "commits_in_window": 0,
            "median_files_per_commit": 0.0,
            "median_lines_per_commit": 0.0,
            "commits_over_budget": 0,
        },
        "baseline_check": {
            "enforced": False,
            "status": "not_configured",
            "regressions": [],
        },
    }


def _is_gardening_header(subject: str, prefixes: Sequence[str]) -> bool:
    if GARDENING_CONVENTIONAL_RE.match(subject) is not None:
        return True
    for prefix in prefixes:
        escaped = re.escape(prefix)
        if re.search(rf"Merge pull request #\d+ from [^/\s]+/{escaped}", subject) is not None:
            return True
        if re.search(rf"Merge branch '{escaped}", subject) is not None:
            return True
    return False


def _matches_any_prefix(name: str, prefixes: Sequence[str]) -> bool:
    return any(name.startswith(prefix) for prefix in prefixes)


def _commit_files_and_lines(files: Sequence[_NumstatFile]) -> tuple[int, int]:
    unique_files = {item.path for item in files}
    total_lines = sum(item.added + item.deleted for item in files)
    return len(unique_files), total_lines


def _collect_churn_and_gardening(
    *,
    repo_root: Path,
    window_cutoff: str,
    current_branch: str,
    gardening: config.GardeningSettings,
    suppression_summary: SuppressionSummary,
    git_runner: GitRunner,
) -> tuple[int, dict[str, object], dict[str, object]]:
    head_log_raw = _git_call(
        git_runner,
        repo_root,
        [
            "log",
            f"--since={window_cutoff}",
            "--no-renames",
            "--no-textconv",
            "--numstat",
            "--format=%x1e%H%x1f%s",
            "HEAD",
        ],
    )
    head_commits = _parse_git_log_numstat(head_log_raw)

    prod_commit_shas: set[str] = set()
    reverts_in_window = 0
    file_commits: dict[str, set[str]] = {}
    file_added: dict[str, int] = {}
    file_deleted: dict[str, int] = {}
    gardening_commits: dict[str, tuple[int, int]] = {}

    for commit in head_commits:
        if REVERT_SUBJECT_RE.match(commit.subject) is not None:
            reverts_in_window += 1
        for item in commit.files:
            if item.is_binary or not is_prod_file(item.path, gardening):
                continue
            prod_commit_shas.add(commit.sha)
            file_commits.setdefault(item.path, set()).add(commit.sha)
            file_added[item.path] = file_added.get(item.path, 0) + item.added
            file_deleted[item.path] = file_deleted.get(item.path, 0) + item.deleted

        if _is_gardening_header(commit.subject, gardening.gardening_branch_prefixes):
            commit_files = commit.files
            if not commit_files and COMMIT_SHA_RE.fullmatch(commit.sha) is not None:
                merge_raw = _git_call(
                    git_runner,
                    repo_root,
                    [
                        "show",
                        "-m",
                        "--first-parent",
                        "--no-renames",
                        "--no-textconv",
                        "--numstat",
                        "--format=",
                        commit.sha,
                        "--",
                    ],
                )
                commit_files = _parse_numstat_lines(merge_raw.splitlines())
            gardening_commits[commit.sha] = _commit_files_and_lines(commit_files)

    refs_raw = _git_call(
        git_runner,
        repo_root,
        ["for-each-ref", "--format=%(refname:short)", "refs/heads/"],
    )
    local_branches_set: set[str] = set()
    for line in refs_raw.splitlines():
        name = line.strip()
        if (
            not name
            or name.startswith("-")
            or ".." in name
            or "//" in name
            or SAFE_BRANCH_REF_RE.fullmatch(name) is None
        ):
            continue
        local_branches_set.add(name)

    local_branches = sorted(local_branches_set)
    matching_branches = [
        b for b in local_branches if _matches_any_prefix(b, gardening.gardening_branch_prefixes)
    ]
    other_branches = [
        b for b in local_branches if not _matches_any_prefix(b, gardening.gardening_branch_prefixes)
    ]

    for branch_name in matching_branches:
        if branch_name == current_branch:
            if other_branches:
                branch_log_raw = _git_call(
                    git_runner,
                    repo_root,
                    [
                        "log",
                        f"--since={window_cutoff}",
                        "--no-renames",
                        "--no-textconv",
                        "--numstat",
                        "--format=%x1e%H%x1f%s",
                        branch_name,
                        "--not",
                        *other_branches,
                        "--",
                    ],
                )
                branch_commits = _parse_git_log_numstat(branch_log_raw)
            else:
                branch_commits = head_commits
            for commit in branch_commits:
                if commit.sha not in gardening_commits:
                    gardening_commits[commit.sha] = _commit_files_and_lines(commit.files)
            continue
        branch_log_raw = _git_call(
            git_runner,
            repo_root,
            [
                "log",
                f"--since={window_cutoff}",
                "--no-renames",
                "--no-textconv",
                "--numstat",
                "--format=%x1e%H%x1f%s",
                f"HEAD..{branch_name}",
                "--",
            ],
        )
        for commit in _parse_git_log_numstat(branch_log_raw):
            if commit.sha not in gardening_commits:
                gardening_commits[commit.sha] = _commit_files_and_lines(commit.files)

    hotspot_rows: list[dict[str, object]] = []
    for rel_path, sha_set in file_commits.items():
        added = file_added.get(rel_path, 0)
        deleted = file_deleted.get(rel_path, 0)
        hotspot_rows.append(
            {
                "path": rel_path,
                "commits": len(sha_set),
                "lines_added": added,
                "lines_deleted": deleted,
                "churn_total": added + deleted,
                "loc": suppression_summary.prod_files_loc.get(rel_path, 0),
                "suppressions_count": suppression_summary.per_file_counts.get(rel_path, 0),
            }
        )
    hotspot_rows.sort(
        key=lambda item: (
            -cast(int, item["commits"]),
            -cast(int, item["churn_total"]),
            cast(str, item["path"]),
        )
    )

    churn_hotspots: dict[str, object] = {
        "prod_files_scanned": len(suppression_summary.prod_files_loc),
        "prod_files_changed_in_window": len(file_commits),
        "reverts_in_window": reverts_in_window,
        "hotspots": hotspot_rows[: gardening.top_hotspots],
    }

    if gardening_commits:
        files_vals = [pair[0] for pair in gardening_commits.values()]
        lines_vals = [pair[1] for pair in gardening_commits.values()]
        over_budget = sum(
            1
            for files_count, lines_count in gardening_commits.values()
            if files_count > gardening.max_files_per_commit
            or lines_count > gardening.max_lines_per_commit
        )
        gardening_activity: dict[str, object] = {
            "commits_in_window": len(gardening_commits),
            "median_files_per_commit": round(float(statistics.median(files_vals)), 2),
            "median_lines_per_commit": round(float(statistics.median(lines_vals)), 2),
            "commits_over_budget": over_budget,
        }
    else:
        gardening_activity = {
            "commits_in_window": 0,
            "median_files_per_commit": 0.0,
            "median_lines_per_commit": 0.0,
            "commits_over_budget": 0,
        }

    return len(prod_commit_shas), churn_hotspots, gardening_activity


def evaluate_baseline(
    baseline: config.GardeningBaseline,
    *,
    waivers_total: int,
    suppressions_total: int,
    boundary_exceptions_total: int,
    check_baseline: bool,
) -> dict[str, object]:
    """Evaluate shrink-only baseline ceilings against current debt counts."""
    targets = (
        ("waivers", waivers_total, baseline.max_waivers),
        ("suppressions", suppressions_total, baseline.max_suppressions),
        ("boundary_exceptions", boundary_exceptions_total, baseline.max_boundary_exceptions),
    )
    if all(limit is None for _, _, limit in targets):
        return {"enforced": False, "status": "not_configured", "regressions": []}

    regressions: list[dict[str, object]] = []
    for metric, current, max_allowed in targets:
        if max_allowed is not None and current > max_allowed:
            regressions.append(
                {
                    "metric": metric,
                    "current": current,
                    "max_allowed": max_allowed,
                }
            )
    return {
        "enforced": bool(check_baseline),
        "status": "fail" if regressions else "pass",
        "regressions": regressions,
    }


def _assert_llm01_safe_value(value: object) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value) is not None or _has_unsafe_unicode(value) or "\\" in value:
            raise HealthMetricsError("unsafe string detected in JSON payload")
        return
    if isinstance(value, list):
        for item in cast(list[object], value):
            _assert_llm01_safe_value(item)
        return
    if isinstance(value, dict):
        for key, item in cast(dict[object, object], value).items():
            if not isinstance(key, str):
                raise HealthMetricsError("non-string key detected in JSON payload")
            _assert_llm01_safe_value(key)
            _assert_llm01_safe_value(item)


def _assert_llm01_safe_payload(payload: dict[str, object]) -> None:
    if frozenset(payload.keys()) != EXPECTED_ROOT_KEYS:
        raise HealthMetricsError("invalid JSON v1.0 root keys")
    _assert_llm01_safe_value(payload)


def collect_health_metrics(
    repo_root: Path,
    *,
    config_path: Path | None = None,
    zero_audit_skip: bool = False,
    check_baseline: bool = False,
    fail_on_expired_waiver: bool = False,
    sensor_reports: Sequence[Path] = (),
    now_utc: datetime | None = None,
    git_runner: GitRunner = _run_git,
) -> tuple[dict[str, object], int]:
    """Collect the complete read-only health metrics JSON v1.0 payload and exit code."""
    if not repo_root.is_dir():
        raise HealthMetricsError("invalid repo root: directory does not exist")

    effective_now = (now_utc.astimezone(UTC) if now_utc is not None else datetime.now(UTC)).replace(
        microsecond=0
    )
    generated_at_utc = effective_now.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_utc = effective_now.date()

    loaded_cfg, _ = load_project_config(repo_root, config_path=config_path)
    gardening = loaded_cfg.gardening if loaded_cfg is not None else config.GardeningSettings()
    audit_exceptions = loaded_cfg.audit.exceptions if loaded_cfg is not None else ()
    parsed_reports = _load_sensor_reports(sensor_reports, repo_root)

    repo_obj, current_branch = _collect_repo_meta(repo_root, git_runner)

    zero_cutoff = (effective_now - timedelta(days=gardening.zero_audit_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    commits_in_zero_audit_window = _count_commits_since(repo_root, zero_cutoff, git_runner)

    if zero_audit_skip and commits_in_zero_audit_window == 0:
        skip_payload = _build_zero_audit_skip_payload(
            generated_at_utc=generated_at_utc,
            repo_obj=repo_obj,
            gardening=gardening,
        )
        _assert_llm01_safe_payload(skip_payload)
        return skip_payload, 0

    waivers = collect_waivers(audit_exceptions, today_utc)
    suppression_summary = collect_suppressions(repo_root, gardening)
    boundary = collect_boundary_exceptions(repo_root, parsed_reports)

    window_cutoff = (effective_now - timedelta(days=gardening.window_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    prod_commits_in_window, churn_hotspots, gardening_activity = _collect_churn_and_gardening(
        repo_root=repo_root,
        window_cutoff=window_cutoff,
        current_branch=current_branch,
        gardening=gardening,
        suppression_summary=suppression_summary,
        git_runner=git_runner,
    )

    large_paths = sorted(
        (
            (path, loc)
            for path, loc in suppression_summary.prod_files_loc.items()
            if loc > LARGE_FILE_THRESHOLD_LOC
        ),
        key=lambda pair: (-pair[1], pair[0]),
    )

    sensor_by_rule: dict[str, int] = {}
    for report in parsed_reports:
        for rule_id, count in report.by_rule.items():
            sensor_by_rule[rule_id] = sensor_by_rule.get(rule_id, 0) + count
    sorted_sensor_rules = dict(sorted(sensor_by_rule.items()))

    baseline_check = evaluate_baseline(
        gardening.baseline,
        waivers_total=cast(int, waivers["total"]),
        suppressions_total=suppression_summary.counts.total,
        boundary_exceptions_total=boundary.total,
        check_baseline=check_baseline,
    )

    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": generated_at_utc,
        "repo": repo_obj,
        "activity": {
            "zero_audit_days": gardening.zero_audit_days,
            "commits_in_zero_audit_window": commits_in_zero_audit_window,
            "zero_audit_skip": False,
            "window_days": gardening.window_days,
            "prod_commits_in_window": prod_commits_in_window,
        },
        "debt_stock": {
            "waivers": waivers,
            "suppressions": {
                "total": suppression_summary.counts.total,
                "by_kind": suppression_summary.counts.by_kind(),
                "prod_files_with_suppressions": suppression_summary.prod_files_with_suppressions,
                "test_files_with_suppressions": suppression_summary.test_files_with_suppressions,
            },
            "boundary_exceptions": {
                "configured": boundary.configured,
                "total": boundary.total,
                "by_rule": boundary.by_rule,
            },
        },
        "churn_hotspots": churn_hotspots,
        "structural_health": {
            "large_files_reference": {
                "threshold_loc": LARGE_FILE_THRESHOLD_LOC,
                "count": len(large_paths),
                "paths_over_threshold": [path for path, _ in large_paths],
            },
            "sensor_violations": {
                "sources": sorted(report.source for report in parsed_reports),
                "total": sum(sorted_sensor_rules.values()),
                "by_rule": sorted_sensor_rules,
            },
        },
        "gardening_activity": gardening_activity,
        "baseline_check": baseline_check,
    }

    _assert_llm01_safe_payload(payload)

    baseline_failed = check_baseline and baseline_check["status"] == "fail"
    waiver_expired = fail_on_expired_waiver and cast(int, waivers["expired"]) >= 1
    exit_code = 1 if (baseline_failed or waiver_expired) else 0
    return payload, exit_code


class _FailClosedArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise HealthMetricsError(f"invalid arguments ({_sanitize_error(ValueError(message))})")


def _build_parser() -> _FailClosedArgumentParser:
    parser = _FailClosedArgumentParser(
        prog="health_metrics.py",
        description="Read-only Code Gardening health metrics collector (JSON v1.0, LLM01-safe).",
    )
    parser.add_argument("--format", dest="output_format", default="json")
    parser.add_argument("--zero-audit-skip", action="store_true")
    parser.add_argument("--check-baseline", action="store_true")
    parser.add_argument("--fail-on-expired-waiver", action="store_true")
    parser.add_argument("--sensor-report", dest="sensor_reports", action="append", default=[])
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--config", dest="config_path", default=None)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    now_utc: datetime | None = None,
    git_runner: GitRunner = _run_git,
) -> int:
    """CLI entry point returning 0 (ok), 1 (baseline/waiver gate fail), or 2 (fail-closed)."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        if args.output_format != "json":
            raise HealthMetricsError("unsupported format (only 'json' is supported)")
        repo_root = Path(args.repo_root)
        config_path = Path(args.config_path) if args.config_path is not None else None
        sensor_reports = [Path(item) for item in args.sensor_reports]

        payload, exit_code = collect_health_metrics(
            repo_root,
            config_path=config_path,
            zero_audit_skip=bool(args.zero_audit_skip),
            check_baseline=bool(args.check_baseline),
            fail_on_expired_waiver=bool(args.fail_on_expired_waiver),
            sensor_reports=sensor_reports,
            now_utc=now_utc,
            git_runner=git_runner,
        )
    except HealthMetricsError as exc:
        sys.stderr.write(f"HEALTH METRICS ERROR: {_sanitize_error(exc)}\n")
        return 2

    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
