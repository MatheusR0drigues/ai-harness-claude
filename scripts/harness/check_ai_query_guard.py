"""Stdlib-only static FinOps and safety guard for Databricks ai_query() calls.

Scans `.sql` and `.py` files for `ai_query(` invocations (including SQL strings passed to
`spark.sql(...)`, `df.selectExpr(...)`, and `F.expr(...)`) and enforces three baseline controls:

1. `missing-fail-on-error`: `failOnError => false` (or `fail_on_error=False` in Python).
2. `missing-output-control`: `responseFormat => ...` or `max_tokens` inside `modelParameters`.
3. `missing-incremental-guard`: incremental containment (`LEFT ANTI JOIN`, `MERGE INTO`,
   `LIMIT <N>`, `TABLESAMPLE`, `NOT EXISTS (...)`, `WHERE` incremental filter, or PySpark
   `.limit()` / `.sample()` / `.merge()` / `how="left_anti"` in the enclosing scope).

Usage:
  python scripts/harness/check_ai_query_guard.py [--root <dir>] [--exclude <prefix> ...] [paths...]

Allowlist: place `ai-query-guard: allow` in a comment on the call line or the previous line.
Exit code: 0 when clean, 1 when findings exist, 2 on invalid CLI arguments.
"""

from __future__ import annotations

import ast
import io
import os
import re
import sys
import tokenize
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


def _resolve_repo_root() -> Path:
    try:
        import config

        return config.REPO_ROOT
    except ModuleNotFoundError:
        return Path(__file__).resolve().parents[2]


REPO_ROOT: Path = _resolve_repo_root()
ALLOW_MARKER = "ai-query-guard: allow"
MAX_FILE_BYTES = 1_000_000
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".sql", ".py"})
DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "tests",
        "docs",
        "specs",
        "plugin",
        ".agents",
        ".harness",
        "build",
        "dist",
        "site-packages",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)

AI_QUERY_CALL_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])ai_query\s*\(")
FAIL_ON_ERROR_RE = re.compile(r"(?i)\bfailonerror\s*=>\s*false\b")
RESPONSE_FORMAT_RE = re.compile(r"(?i)\bresponseformat\s*=>")
MODEL_PARAMETERS_RE = re.compile(r"(?i)\bmodelparameters\s*=>")
MAX_TOKENS_RE = re.compile(r"(?i)['\"]?max_tokens['\"]?")

INCREMENTAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:left\s+)?anti\s+join\b"),
    re.compile(r"(?i)\bmerge\s+into\b"),
    re.compile(
        r"(?i)\blimit\s+(?:(?:\d+|__EXPR__|:[A-Za-z_]\w*)\b|\$\{[^}]+\}|\{[A-Za-z_]\w*\}|\?(?![A-Za-z0-9_]))"
    ),
    re.compile(r"(?i)\btablesample\b"),
    re.compile(r"(?i)\bnot\s+exists\s*\("),
)
WHERE_RE = re.compile(r"(?i)\bwhere\b")
WHERE_INCREMENTAL_MARKER_RE = re.compile(
    r"(?i)(?:\b(?:_input_hash|_prompt_version|_model_id|_processed_at"
    r"|watermark|delta\w*|batch_id|_batch_id|updated_at|ingested_at)\b"
    r"|\bmod\s*\(\s*abs\s*\(\s*hash\s*\()"
)

HINT = (
    "Add failOnError => false (unpacking response/errorMessage), enforce output control "
    "(responseFormat or modelParameters with max_tokens), and guard the stage with "
    "LEFT ANTI JOIN / MERGE / LIMIT / incremental WHERE filter. For an audited exception, "
    f"add `{ALLOW_MARKER}` in a comment on the call line or immediately preceding line."
)


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.message}"


@dataclass(frozen=True, slots=True)
class _SqlLexResult:
    masked: str
    no_comments: str
    allow_lines: frozenset[int]


def _lex_sql(text: str, base_line: int = 1) -> _SqlLexResult:
    """Single-pass SQL lexer masking comments and string literals while preserving newlines."""
    n = len(text)
    masked: list[str] = []
    no_comments: list[str] = []
    allow_lines: set[int] = set()
    line = base_line
    i = 0

    while i < n:
        ch = text[i]

        # Line comment: -- ...
        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            end = text.find("\n", i + 2)
            if end == -1:
                end = n
            comment = text[i:end]
            if ALLOW_MARKER in comment:
                allow_lines.add(line)
            spaces = " " * (end - i)
            masked.append(spaces)
            no_comments.append(spaces)
            i = end
            continue

        # Block comment: /* ... */
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            masked.append("  ")
            no_comments.append("  ")
            i += 2
            line_buf: list[str] = []
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    if ALLOW_MARKER in "".join(line_buf):
                        allow_lines.add(line)
                    masked.append("  ")
                    no_comments.append("  ")
                    i += 2
                    break
                cur = text[i]
                if cur == "\n":
                    if ALLOW_MARKER in "".join(line_buf):
                        allow_lines.add(line)
                    line_buf.clear()
                    masked.append("\n")
                    no_comments.append("\n")
                    line += 1
                else:
                    line_buf.append(cur)
                    masked.append(" ")
                    no_comments.append(" ")
                i += 1
            else:
                if ALLOW_MARKER in "".join(line_buf):
                    allow_lines.add(line)
            continue

        # Quoted strings / identifiers: '...', "...", `...`
        if ch in ("'", '"', "`"):
            quote = ch
            masked.append(quote)
            no_comments.append(quote)
            i += 1
            while i < n:
                cur = text[i]
                if cur == quote:
                    if i + 1 < n and text[i + 1] == quote:
                        masked.append("  ")
                        no_comments.append(quote + quote)
                        i += 2
                        continue
                    masked.append(quote)
                    no_comments.append(quote)
                    i += 1
                    break
                if cur == "\\" and quote != "`" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "\n":
                        masked.append(" \n")
                        no_comments.append("\\\n")
                        line += 1
                    else:
                        masked.append("  ")
                        no_comments.append(cur + nxt)
                    i += 2
                    continue
                if cur == "\n":
                    masked.append("\n")
                    no_comments.append("\n")
                    line += 1
                else:
                    masked.append(" ")
                    no_comments.append(cur)
                i += 1
            continue

        if ch == "\n":
            line += 1
        masked.append(ch)
        no_comments.append(ch)
        i += 1

    return _SqlLexResult(
        masked="".join(masked),
        no_comments="".join(no_comments),
        allow_lines=frozenset(allow_lines),
    )


def _split_top_level_statements(masked: str) -> list[tuple[int, int]]:
    """Return (start, end) offsets for SQL statements split by top-level semicolons."""
    spans: list[tuple[int, int]] = []
    start = 0
    depth = 0
    for idx, ch in enumerate(masked):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth > 0:
                depth -= 1
        elif ch == ";" and depth == 0:
            spans.append((start, idx))
            start = idx + 1
    if start < len(masked):
        spans.append((start, len(masked)))
    return spans


def _find_matching_paren(masked: str, open_idx: int, limit_idx: int) -> int:
    """Find matching ')' in masked SQL starting at open_idx."""
    depth = 0
    for idx in range(open_idx, limit_idx):
        ch = masked[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
    return limit_idx


def _find_arg_value_end(args_masked: str, start_idx: int) -> int:
    """Find the end offset of a SQL argument value in masked args (depth-0 comma or end)."""
    depth = 0
    for idx in range(start_idx, len(args_masked)):
        ch = args_masked[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth > 0:
                depth -= 1
        elif ch == "," and depth == 0:
            return idx
    return len(args_masked)


def _has_sql_incremental_guard(stmt_masked: str) -> bool:
    if any(pattern.search(stmt_masked) is not None for pattern in INCREMENTAL_PATTERNS):
        return True
    where_match = WHERE_RE.search(stmt_masked)
    if where_match is None:
        return False
    return WHERE_INCREMENTAL_MARKER_RE.search(stmt_masked[where_match.end() :]) is not None


def _scan_sql_text_with_stats(
    text: str,
    rel_path: str,
    base_line: int = 1,
    extra_incremental_context: bool = False,
    external_allow_lines: frozenset[int] = frozenset(),
    force_allowed: bool = False,
) -> tuple[list[Finding], int]:
    if "ai_query" not in text.lower():
        return [], 0

    lexed = _lex_sql(text, base_line=base_line)
    allow_lines = lexed.allow_lines | external_allow_lines
    findings: list[Finding] = []
    allowed_count = 0

    for stmt_start, stmt_end in _split_top_level_statements(lexed.masked):
        stmt_masked = lexed.masked[stmt_start:stmt_end]
        if "ai_query" not in stmt_masked.lower():
            continue
        has_incremental = extra_incremental_context or _has_sql_incremental_guard(stmt_masked)

        for match in AI_QUERY_CALL_RE.finditer(stmt_masked):
            call_start = stmt_start + match.start()
            open_paren = stmt_start + match.end() - 1
            close_paren = _find_matching_paren(lexed.masked, open_paren, stmt_end)
            args_start = open_paren + 1
            args_masked = lexed.masked[args_start:close_paren]
            args_no_comments = lexed.no_comments[args_start:close_paren]
            call_line = base_line + lexed.masked[:call_start].count("\n")

            if force_allowed or call_line in allow_lines or (call_line - 1) in allow_lines:
                allowed_count += 1
                continue

            if FAIL_ON_ERROR_RE.search(args_masked) is None:
                findings.append(
                    Finding(
                        path=rel_path,
                        line=call_line,
                        rule="missing-fail-on-error",
                        message="ai_query() sem failOnError => false",
                    )
                )

            has_model_params_max_tokens = False
            for mp_match in MODEL_PARAMETERS_RE.finditer(args_masked):
                val_start = mp_match.end()
                val_end = _find_arg_value_end(args_masked, val_start)
                if MAX_TOKENS_RE.search(args_no_comments[val_start:val_end]) is not None:
                    has_model_params_max_tokens = True
                    break

            has_output_control = (
                RESPONSE_FORMAT_RE.search(args_masked) is not None or has_model_params_max_tokens
            )
            if not has_output_control:
                findings.append(
                    Finding(
                        path=rel_path,
                        line=call_line,
                        rule="missing-output-control",
                        message="ai_query() sem responseFormat ou max_tokens",
                    )
                )

            if not has_incremental:
                findings.append(
                    Finding(
                        path=rel_path,
                        line=call_line,
                        rule="missing-incremental-guard",
                        message="ai_query() sem filtro incremental ou LIMIT",
                    )
                )

    return findings, allowed_count


def scan_sql_text(
    text: str,
    rel_path: str,
    base_line: int = 1,
    extra_incremental_context: bool = False,
    external_allow_lines: frozenset[int] = frozenset(),
) -> list[Finding]:
    """Scan SQL text for unsafe `ai_query()` invocations."""
    findings, _ = _scan_sql_text_with_stats(
        text,
        rel_path,
        base_line=base_line,
        extra_incremental_context=extra_incremental_context,
        external_allow_lines=external_allow_lines,
    )
    return findings


def _collect_python_allow_lines(text: str) -> frozenset[int] | None:
    """Return 1-based line numbers containing `# ... ai-query-guard: allow`, or None on error."""
    allow_lines: set[int] = set()
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT and ALLOW_MARKER in tok.string:
                allow_lines.add(tok.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        return None
    return frozenset(allow_lines)


def _is_left_anti_arg(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip().lower() in {"left_anti", "leftanti", "anti"}
    return False


def _scope_has_pyspark_containment(nodes: Sequence[ast.stmt]) -> bool:
    """Detect `.limit()`, `.sample()`, `.merge()`, or `left_anti` join in current scope only."""
    stack: list[ast.AST] = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in {"limit", "sample", "merge"}:
                return True
            if attr == "join":
                if any(_is_left_anti_arg(arg) for arg in node.args):
                    return True
                for kw in node.keywords:
                    if kw.arg == "how" and _is_left_anti_arg(kw.value):
                        return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _extract_sql_from_expr(
    node: ast.AST,
    bindings: dict[str, tuple[str, int]],
) -> tuple[str, int] | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, node.lineno
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                end_ln = value.end_lineno if value.end_lineno is not None else value.lineno
                nl_pad = "\n" * max(0, end_ln - value.lineno)
                parts.append(f"__EXPR__{nl_pad}")
        return "".join(parts), node.lineno
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _extract_sql_from_expr(node.left, bindings)
        right = _extract_sql_from_expr(node.right, bindings)
        if left is None and right is None:
            return None
        left_text, left_line = left if left is not None else ("__EXPR__", node.left.lineno)
        right_text, right_line = right if right is not None else ("__EXPR__", node.right.lineno)
        left_end_line = left_line + left_text.count("\n")
        sep = "\n" * max(0, right_line - left_end_line)
        return f"{left_text}{sep}{right_text}", left_line
    return None


def _dict_has_max_tokens(node: ast.AST) -> bool:
    if isinstance(node, ast.Dict):
        for key in node.keys:
            if isinstance(key, ast.Constant) and key.value == "max_tokens":
                return True
    elif isinstance(node, ast.Call):
        for kw in node.keywords:
            if kw.arg == "max_tokens":
                return True
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        return MAX_TOKENS_RE.search(node.value) is not None
    return False


def _evaluate_direct_python_ai_query(
    call: ast.Call,
    rel_path: str,
    has_incremental: bool,
    allow_lines: frozenset[int],
) -> tuple[list[Finding], int]:
    if call.lineno in allow_lines or (call.lineno - 1) in allow_lines:
        return [], 1

    kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}

    fail_node = kw_map.get("fail_on_error") or kw_map.get("failOnError")
    has_fail_on_error = isinstance(fail_node, ast.Constant) and fail_node.value is False

    resp_node = kw_map.get("response_format") or kw_map.get("responseFormat")
    has_response_format = resp_node is not None and not (
        isinstance(resp_node, ast.Constant) and resp_node.value is None
    )

    model_params_node = kw_map.get("model_parameters") or kw_map.get("modelParameters")
    has_max_tokens = model_params_node is not None and _dict_has_max_tokens(model_params_node)

    findings: list[Finding] = []
    if not has_fail_on_error:
        findings.append(
            Finding(
                path=rel_path,
                line=call.lineno,
                rule="missing-fail-on-error",
                message="ai_query() sem failOnError => false",
            )
        )
    if not (has_response_format or has_max_tokens):
        findings.append(
            Finding(
                path=rel_path,
                line=call.lineno,
                rule="missing-output-control",
                message="ai_query() sem responseFormat ou max_tokens",
            )
        )
    if not has_incremental:
        findings.append(
            Finding(
                path=rel_path,
                line=call.lineno,
                rule="missing-incremental-guard",
                message="ai_query() sem filtro incremental ou LIMIT",
            )
        )
    return findings, 0


def _sql_arg_nodes(call: ast.Call) -> list[ast.AST]:
    if isinstance(call.func, ast.Attribute) and call.func.attr == "selectExpr":
        return list(call.args)
    if call.args:
        return [call.args[0]]
    for kw in call.keywords:
        if kw.arg in {"sqlQuery", "query", "expr"}:
            return [kw.value]
    return []


def _is_sql_exec_call(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr in {"sql", "selectExpr", "expr"}
    if isinstance(call.func, ast.Name):
        return call.func.id == "expr"
    return False


def _is_direct_ai_query_call(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Name):
        return call.func.id == "ai_query"
    if isinstance(call.func, ast.Attribute):
        return call.func.attr == "ai_query"
    return False


class _PythonAstScanner(ast.NodeVisitor):
    def __init__(self, rel_path: str, allow_lines: frozenset[int]) -> None:
        self.rel_path = rel_path
        self.allow_lines = allow_lines
        self.bindings: dict[str, tuple[str, int]] = {}
        self.has_containment = False
        self.findings: list[Finding] = []
        self.allowed_count = 0

    def scan_block(self, body: Sequence[ast.stmt]) -> None:
        prev_bindings = self.bindings
        prev_containment = self.has_containment
        self.bindings = dict(prev_bindings)
        self.has_containment = _scope_has_pyspark_containment(body)
        try:
            for stmt in body:
                self.visit(stmt)
        finally:
            self.bindings = prev_bindings
            self.has_containment = prev_containment

    def visit_Module(self, node: ast.Module) -> None:
        self.scan_block(node.body)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        self.scan_block(node.body)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        self.scan_block(node.body)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        self.scan_block(node.body)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        extracted = _extract_sql_from_expr(node.value, self.bindings)
        for target in node.targets:
            if isinstance(target, ast.Name):
                if extracted is not None:
                    self.bindings[target.id] = extracted
                else:
                    self.bindings.pop(target.id, None)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is None:
            return
        self.visit(node.value)
        if isinstance(node.target, ast.Name):
            extracted = _extract_sql_from_expr(node.value, self.bindings)
            if extracted is not None:
                self.bindings[node.target.id] = extracted
            else:
                self.bindings.pop(node.target.id, None)

    def visit_Call(self, node: ast.Call) -> None:
        if _is_sql_exec_call(node):
            outer_allowed = node.lineno in self.allow_lines or (node.lineno - 1) in self.allow_lines
            for arg_node in _sql_arg_nodes(node):
                extracted = _extract_sql_from_expr(arg_node, self.bindings)
                if extracted is None:
                    continue
                sql_text, base_line = extracted
                sub_findings, sub_allowed = _scan_sql_text_with_stats(
                    sql_text,
                    self.rel_path,
                    base_line=base_line,
                    extra_incremental_context=self.has_containment,
                    external_allow_lines=self.allow_lines,
                    force_allowed=outer_allowed,
                )
                self.findings.extend(sub_findings)
                self.allowed_count += sub_allowed
        elif _is_direct_ai_query_call(node):
            sub_findings, sub_allowed = _evaluate_direct_python_ai_query(
                node,
                self.rel_path,
                self.has_containment,
                self.allow_lines,
            )
            self.findings.extend(sub_findings)
            self.allowed_count += sub_allowed

        self.generic_visit(node)


def _scan_python_text_with_stats(text: str, rel_path: str) -> tuple[list[Finding], int]:
    if "ai_query" not in text.lower():
        return [], 0

    allow_lines = _collect_python_allow_lines(text)
    if allow_lines is None:
        return [], 0

    try:
        tree = ast.parse(text, filename=rel_path)
    except (SyntaxError, ValueError):
        return [], 0

    scanner = _PythonAstScanner(rel_path, allow_lines)
    scanner.visit(tree)
    return scanner.findings, scanner.allowed_count


def scan_python_text(text: str, rel_path: str) -> list[Finding]:
    """Scan Python source for unsafe `ai_query()` calls via AST and tokenizer."""
    findings, _ = _scan_python_text_with_stats(text, rel_path)
    return findings


def _read_source_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES or b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _normalize_exclude(prefix: str) -> str:
    norm = prefix.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.strip("/")


def _is_excluded_rel(rel_posix: str, excluded_prefixes: Sequence[str]) -> bool:
    for prefix in excluded_prefixes:
        if not prefix:
            continue
        if rel_posix == prefix or rel_posix.startswith(f"{prefix}/"):
            return True
    return False


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return PurePosixPath(path.as_posix()).as_posix()


def _iter_target_files(
    targets: Sequence[str],
    root: Path,
    excluded_prefixes: Sequence[str],
) -> tuple[list[Path], str | None]:
    """Collect `.sql` and `.py` files to scan; returns (files, cli_error)."""
    root_resolved = root.resolve()
    collected: list[Path] = []
    seen: set[Path] = set()

    def add_if_valid(file_path: Path) -> None:
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        try:
            resolved = file_path.resolve()
        except OSError:
            return
        if not resolved.is_relative_to(root_resolved):
            return
        rel = resolved.relative_to(root_resolved).as_posix()
        if _is_excluded_rel(rel, excluded_prefixes):
            return
        if resolved not in seen:
            seen.add(resolved)
            collected.append(resolved)

    def walk_dir(directory: Path) -> None:
        try:
            dir_resolved = directory.resolve()
        except OSError:
            return
        if not dir_resolved.is_relative_to(root_resolved):
            return
        for dirpath, dirnames, filenames in os.walk(dir_resolved):
            dir_path = Path(dirpath)
            kept: list[str] = []
            for dname in sorted(dirnames):
                if dname in DEFAULT_EXCLUDED_DIRS:
                    continue
                try:
                    sub_resolved = (dir_path / dname).resolve()
                except OSError:
                    continue
                if not sub_resolved.is_relative_to(root_resolved):
                    continue
                sub_rel = sub_resolved.relative_to(root_resolved).as_posix()
                if _is_excluded_rel(sub_rel, excluded_prefixes):
                    continue
                kept.append(dname)
            dirnames[:] = kept
            for fname in sorted(filenames):
                add_if_valid(dir_path / fname)

    if not targets:
        walk_dir(root_resolved)
        return collected, None

    for raw_target in targets:
        candidate = Path(raw_target)
        target_path = candidate if candidate.is_absolute() else (root / candidate)
        if not target_path.exists():
            if target_path.is_symlink():
                continue
            return [], f"path not found: {raw_target}"
        try:
            resolved_target = target_path.resolve()
        except OSError:
            continue
        if not resolved_target.is_relative_to(root_resolved):
            continue
        if resolved_target.is_dir():
            walk_dir(resolved_target)
        elif resolved_target.is_file():
            add_if_valid(target_path)
        else:
            return [], f"unsupported path type: {raw_target}"

    return collected, None


def scan_files(files: Iterable[Path], root: Path) -> tuple[list[Finding], int]:
    """Scan an iterable of `.sql` / `.py` files and return (findings, allowed_count)."""
    findings: list[Finding] = []
    allowed_count = 0
    for path in files:
        if not path.is_file():
            continue
        text = _read_source_text(path)
        if text is None:
            continue
        rel = _rel_posix(path, root)
        suffix = path.suffix.lower()
        if suffix == ".sql":
            sub_findings, sub_allowed = _scan_sql_text_with_stats(text, rel)
        elif suffix == ".py":
            sub_findings, sub_allowed = _scan_python_text_with_stats(text, rel)
        else:
            continue
        findings.extend(sub_findings)
        allowed_count += sub_allowed
    return findings, allowed_count


def _parse_cli_args(
    args: Sequence[str],
    default_root: Path,
) -> tuple[Path, list[str], list[str], bool, str | None]:
    """Parse CLI args returning (root, excludes, targets, show_help, error)."""
    effective_root = default_root
    excludes: list[str] = []
    targets: list[str] = []
    idx = 0
    only_positionals = False

    while idx < len(args):
        arg = args[idx]
        if not only_positionals and arg == "--":
            only_positionals = True
            idx += 1
            continue
        if not only_positionals and arg in ("-h", "--help"):
            return effective_root, excludes, targets, True, None
        if not only_positionals and arg == "--root":
            if idx + 1 >= len(args):
                return effective_root, excludes, targets, False, "--root requires a directory"
            effective_root = Path(args[idx + 1])
            idx += 2
            continue
        if not only_positionals and arg.startswith("--root="):
            effective_root = Path(arg.split("=", 1)[1])
            idx += 1
            continue
        if not only_positionals and arg == "--exclude":
            if idx + 1 >= len(args):
                return effective_root, excludes, targets, False, "--exclude requires a prefix"
            excludes.append(_normalize_exclude(args[idx + 1]))
            idx += 2
            continue
        if not only_positionals and arg.startswith("--exclude="):
            excludes.append(_normalize_exclude(arg.split("=", 1)[1]))
            idx += 1
            continue
        if not only_positionals and arg.startswith("-"):
            return effective_root, excludes, targets, False, f"unknown option: {arg}"
        targets.append(arg)
        idx += 1

    if not effective_root.is_dir():
        return (
            effective_root,
            excludes,
            targets,
            False,
            f"root is not a directory: {effective_root}",
        )

    return effective_root, excludes, targets, False, None


def main(argv: Sequence[str] | None = None, root: Path = REPO_ROOT) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    effective_root, excludes, targets, show_help, parse_error = _parse_cli_args(args, root)
    if show_help:
        print(
            "Usage: python scripts/harness/check_ai_query_guard.py "
            "[--root <dir>] [--exclude <prefix> ...] [paths...]"
        )
        return 0
    if parse_error is not None:
        print(f"AI QUERY GUARD USAGE ERROR: {parse_error}")
        return 2

    files, target_error = _iter_target_files(targets, effective_root, excludes)
    if target_error is not None:
        print(f"AI QUERY GUARD USAGE ERROR: {target_error}")
        return 2

    findings, allowed_count = scan_files(files, effective_root)
    if not findings:
        suffix = f" (allowed markers: {allowed_count})" if allowed_count else ""
        print(f"AI QUERY GUARD PASSED{suffix}")
        return 0

    print(f"AI QUERY GUARD FAILED: {len(findings)} finding(s)")
    for finding in findings:
        print(f"  {finding.render()}")
    if allowed_count:
        print(f"  (allowed markers: {allowed_count})")
    print("--- fix hint ---")
    print(HINT)
    return 1


if __name__ == "__main__":
    sys.exit(main())
