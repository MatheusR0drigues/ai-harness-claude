"""Gate: unit tests must not silence checks or drop test coverage without written justification.

Static checks (AST + tokenize, offline):
  unjustified-skip         @pytest.mark.skip / skipif without >= 10 descriptive chars
  unjustified-xfail        @pytest.mark.xfail without >= 10 descriptive chars
  unjustified-noqa         # noqa comment without >= 10 descriptive chars
  unjustified-type-ignore  # type: ignore comment without >= 10 descriptive chars

Differential checks (--base-ref <ref>):
  test-file-removed        monitored test file removed compared to <ref>
  test-count-regression    net drop in AST-extracted `def test_` / `async def test_`
  tests-as-data-modified   opt-in protected fixture modified without audit reason

Exit code: 0 when clean, 1 when violations exist, 2 on usage/config/git errors. Stdlib only.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import io
import os
import re
import subprocess
import sys
import tokenize
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NoReturn, cast

ROOT_MARKERS = (".harness/config.toml", "harness.toml", ".git")
DOTDIR_CONFIG_FILE = ".harness/config.toml"
CONFIG_FILE = "harness.toml"
TEST_INTEGRITY_KEYS = frozenset({"include", "exempt_paths", "protected_fixtures"})
DEFAULT_TARGET = "tests"
MIN_JUSTIFICATION_LEN = 10
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)
_WILDCARD_CHARS = frozenset("*?[")

SKIP_DECORATORS = frozenset({"pytest.mark.skip", "pytest.mark.skipif"})
XFAIL_DECORATORS = frozenset({"pytest.mark.xfail"})
NOQA_RE = re.compile(
    r"#\s*(?i:noqa)\b(?:\s*:\s*(?:ALL|[A-Z]{1,8}[0-9]{1,5})(?:\s*,\s*(?:ALL|[A-Z]{1,8}[0-9]{1,5}))*)?"
)
TYPE_IGNORE_RE = re.compile(r"#\s*(?i:type)\s*:\s*(?i:ignore)\b(?:\s*\[[^\]]*\])?")
ALLOW_REDUCTION_RE = re.compile(r"^#\s*(?i:test-integrity)\s*:\s*(?i:allow-reduction)\b(.*)$")
BASE_REF_RE = re.compile(r"^[A-Za-z0-9_./~^-]+$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True, slots=True)
class Violation:
    path: str
    line: int
    rule: str
    detail: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.detail}"


@dataclass(frozen=True, slots=True)
class IntegrityScope:
    include: tuple[str, ...]
    exempt_paths: tuple[str, ...]
    protected_fixtures: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TestDelta:
    path: str
    base_count: int
    current_count: int

    @property
    def delta(self) -> int:
        return self.current_count - self.base_count


class ConfigScopeError(ValueError):
    """Config `[test_integrity]` cannot be read or does not match the schema."""


class BaseRefError(ValueError):
    """`--base-ref` is invalid, missing or executed outside a Git repository."""


class _StdoutArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that sends usage and error diagnostics to stdout with exit code 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stdout)
        print(f"ERROR: {message}")
        raise SystemExit(2)


def find_root(start: Path | None = None) -> Path:
    """Closest folder at or above `start` (default: cwd) holding harness config or .git."""
    origin = (Path.cwd() if start is None else start).resolve()
    for candidate in (origin, *origin.parents):
        if any((candidate / marker).exists() for marker in ROOT_MARKERS):
            return candidate
    return origin


def _dotted(node: ast.expr) -> str:
    """`a.b.c` for a chain of attributes over a name; empty for anything else."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return ""
    parts.append(current.id)
    return ".".join(reversed(parts))


def _clean_justification(text: str) -> str:
    cleaned = text.strip().strip("#-:;,").strip()
    return " ".join(cleaned.split())


def _comment_justification(comment_text: str) -> str:
    """Extract descriptive justification text from a comment, stripping all directives."""
    stripped = comment_text
    while True:
        updated = NOQA_RE.sub(" ", stripped)
        updated = TYPE_IGNORE_RE.sub(" ", updated)
        if updated == stripped:
            break
        stripped = updated
    return _clean_justification(stripped)


def _tokenize_comments(source: str) -> dict[int, str]:
    comments: dict[int, str] = {}
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT:
                comments[token.start[0]] = token.string
    except tokenize.TokenError:
        return comments
    return comments


def _is_dedicated_comment_line(
    lines: Sequence[str], lineno: int, comments_by_line: dict[int, str]
) -> bool:
    if lineno < 1 or lineno > len(lines):
        return False
    if lineno not in comments_by_line:
        return False
    return lines[lineno - 1].lstrip().startswith("#")


def _reason_kwarg_text(dec: ast.expr) -> str | None:
    if not isinstance(dec, ast.Call):
        return None
    for kw in dec.keywords:
        if (
            kw.arg == "reason"
            and isinstance(kw.value, ast.Constant)
            and isinstance(kw.value.value, str)
        ):
            return kw.value.value
    return None


class _IntegrityVisitor(ast.NodeVisitor):
    """Collect unjustified pytest skip/skipif/xfail decorators, resolving import aliases."""

    def __init__(self, path: str, lines: Sequence[str], comments: dict[int, str]) -> None:
        self.path = path
        self.lines = lines
        self.comments = comments
        self.aliases: dict[str, str] = {}
        self.violations: list[Violation] = []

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

    def _resolve_decorator(self, dec: ast.expr) -> tuple[str, str]:
        target = dec.func if isinstance(dec, ast.Call) else dec
        dotted = _dotted(target)
        if not dotted:
            return "", ""
        head, _, rest = dotted.partition(".")
        resolved = self.aliases.get(head, head) + (f".{rest}" if rest else "")
        return dotted, resolved

    def _has_decorator_justification(self, dec: ast.expr) -> bool:
        reason = _reason_kwarg_text(dec)
        if reason is not None and len(_clean_justification(reason)) >= MIN_JUSTIFICATION_LEN:
            return True
        end_line = dec.end_lineno if dec.end_lineno is not None else dec.lineno
        for lineno in range(dec.lineno, end_line + 1):
            comment = self.comments.get(lineno)
            if comment and len(_comment_justification(comment)) >= MIN_JUSTIFICATION_LEN:
                return True
        prev_line = dec.lineno - 1
        if _is_dedicated_comment_line(self.lines, prev_line, self.comments):
            prev_comment = self.comments[prev_line]
            if len(_comment_justification(prev_comment)) >= MIN_JUSTIFICATION_LEN:
                return True
        return False

    def _check_decorators(self, decorators: Sequence[ast.expr]) -> None:
        for dec in decorators:
            dotted, resolved = self._resolve_decorator(dec)
            if resolved in SKIP_DECORATORS:
                rule = "unjustified-skip"
            elif resolved in XFAIL_DECORATORS:
                rule = "unjustified-xfail"
            else:
                continue
            if not self._has_decorator_justification(dec):
                detail = (
                    f"@{dotted} requires a written justification (>= {MIN_JUSTIFICATION_LEN} chars)"
                )
                self.violations.append(Violation(self.path, dec.lineno, rule, detail))

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_decorators(node.decorator_list)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._check_decorators(node.decorator_list)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._check_decorators(node.decorator_list)
        self.generic_visit(node)


def _check_comment_directives(
    path: str, lines: Sequence[str], comments: dict[int, str]
) -> list[Violation]:
    found: list[Violation] = []
    for lineno in sorted(comments):
        comment = comments[lineno]
        matched: list[tuple[str, str]] = []
        if NOQA_RE.search(comment):
            matched.append(("unjustified-noqa", "# noqa"))
        if TYPE_IGNORE_RE.search(comment):
            matched.append(("unjustified-type-ignore", "# type: ignore"))
        if not matched:
            continue
        if len(_comment_justification(comment)) >= MIN_JUSTIFICATION_LEN:
            continue
        prev_line = lineno - 1
        if _is_dedicated_comment_line(lines, prev_line, comments) and (
            len(_comment_justification(comments[prev_line])) >= MIN_JUSTIFICATION_LEN
        ):
            continue
        for rule, label in matched:
            found.append(
                Violation(
                    path,
                    lineno,
                    rule,
                    f"{label} requires a written justification (>= {MIN_JUSTIFICATION_LEN} chars)",
                )
            )
    return found


def check_source(source: str, path: str) -> list[Violation]:
    """Static test integrity violations in one Python source."""
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return [Violation(path, exc.lineno or 0, "syntax", "file cannot be parsed")]
    lines = source.splitlines()
    comments = _tokenize_comments(source)
    visitor = _IntegrityVisitor(path, lines, comments)
    visitor.visit(tree)
    violations = list(visitor.violations)
    violations.extend(_check_comment_directives(path, lines, comments))
    violations.sort(key=lambda item: (item.line, item.rule))
    return violations


def count_test_functions(source: str) -> int:
    """Count AST-extracted `def test_*` and `async def test_*` functions and methods."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    )


def _extract_allow_reduction_reason(source: str) -> str:
    """Return the longest valid `# test-integrity: allow-reduction - <reason>` in comments."""
    comments = _tokenize_comments(source)
    best = ""
    for lineno in sorted(comments):
        match = ALLOW_REDUCTION_RE.match(comments[lineno])
        if match:
            reason = _clean_justification(match.group(1))
            if len(reason) > len(best):
                best = reason
    return best


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def iter_python_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix == ".py" else []
    collected: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(target):
        base = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if d not in EXCLUDED_DIRS and not (base / d / ".git").exists()
        )
        for name in sorted(filenames):
            if name.endswith(".py"):
                collected.append(base / name)
    return collected


def _discover_test_dirs(repo: Path, max_depth: int = 3) -> list[Path]:
    """Find directories named DEFAULT_TARGET up to `max_depth` levels below `repo`."""
    found: list[Path] = []
    root_resolved = repo.resolve()
    for dirpath, dirnames, _ in os.walk(repo):
        base = Path(dirpath)
        try:
            depth = len(base.resolve().relative_to(root_resolved).parts)
        except ValueError:
            dirnames[:] = []
            continue
        filtered = sorted(
            d for d in dirnames if d not in EXCLUDED_DIRS and not (base / d / ".git").exists()
        )
        if DEFAULT_TARGET in filtered and (base / DEFAULT_TARGET).is_dir():
            found.append(base / DEFAULT_TARGET)
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in filtered if d != DEFAULT_TARGET]
    return found


def _string_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ConfigScopeError(f"{where} must be a list of strings")
    items = cast(list[object], value)
    if not all(isinstance(item, str) and bool(item.strip()) for item in items):
        raise ConfigScopeError(f"{where} must be a list of non-empty strings")
    return tuple(cast(list[str], items))


def _resolve_config_path(root: Path) -> tuple[Path, str]:
    dotdir = root / DOTDIR_CONFIG_FILE
    if dotdir.is_file():
        return dotdir, DOTDIR_CONFIG_FILE
    return root / CONFIG_FILE, CONFIG_FILE


def load_scope(root: Path, config_path: Path | None = None) -> IntegrityScope:
    """Return `IntegrityScope` from `[test_integrity]` in harness config or explicit `--config`."""
    if config_path is not None:
        candidate = config_path if config_path.is_absolute() else root / config_path
        if not candidate.is_file():
            raise ConfigScopeError(f"config file does not exist: {config_path}")
        path, label = candidate, config_path.as_posix()
    else:
        path, label = _resolve_config_path(root)
        if not path.is_file():
            return IntegrityScope((), (), ())
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigScopeError(f"{label} is not valid TOML: {exc}") from exc
    table = data.get("test_integrity", {})
    if not isinstance(table, dict):
        raise ConfigScopeError("[test_integrity] must be a table")
    section = cast(dict[str, object], table)
    for key in section:
        if key not in TEST_INTEGRITY_KEYS:
            raise ConfigScopeError(
                f"[test_integrity]: unknown key `{key}` "
                "(supported: exempt_paths, include, protected_fixtures)"
            )
    return IntegrityScope(
        include=_string_list(section.get("include", []), "test_integrity.include"),
        exempt_paths=_string_list(section.get("exempt_paths", []), "test_integrity.exempt_paths"),
        protected_fixtures=_string_list(
            section.get("protected_fixtures", []), "test_integrity.protected_fixtures"
        ),
    )


def _glob_variants(pattern: str) -> frozenset[str]:
    """fnmatch patterns equivalent to `pattern` where `**/` may also match zero directories."""
    found = {pattern}
    pending = [pattern]
    while pending:
        current = pending.pop()
        candidates: list[str] = []
        if current.startswith("**/"):
            candidates.append(current[3:])
        if "/**/" in current:
            candidates.append(current.replace("/**/", "/", 1))
        for candidate in candidates:
            if candidate not in found:
                found.add(candidate)
                pending.append(candidate)
    return frozenset(found)


def _matches_pattern(rel: str, pattern: str) -> bool:
    norm = pattern.replace("\\", "/")
    prefix = norm.rstrip("/")
    if prefix and (rel == prefix or rel.startswith(f"{prefix}/")):
        return True
    return any(fnmatch.fnmatch(rel, variant) for variant in _glob_variants(norm))


def _matches_any(rel: str, patterns: Sequence[str]) -> bool:
    return any(_matches_pattern(rel, pattern) for pattern in patterns)


def _static_roots(repo: Path, include: Sequence[str]) -> list[Path] | None:
    """Return deduplicated existing roots for static include prefixes, or None to walk `repo`."""
    repo_resolved = repo.resolve()
    candidates: list[Path] = []
    for pattern in include:
        norm = pattern.replace("\\", "/").strip("/")
        if not norm:
            return None
        static_parts: list[str] = []
        for segment in norm.split("/"):
            if not segment or any(ch in _WILDCARD_CHARS for ch in segment):
                break
            static_parts.append(segment)
        if not static_parts:
            return None
        candidate = repo.joinpath(*static_parts)
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(repo_resolved):
            return None
        if candidate.exists():
            candidates.append(resolved)
    deduped: list[Path] = []
    for resolved in sorted(set(candidates), key=lambda p: (len(p.parts), p.as_posix())):
        if any(resolved == kept or resolved.is_relative_to(kept) for kept in deduped):
            continue
        deduped.append(resolved)
    return deduped


def _is_test_file(rel: str) -> bool:
    pure = PurePosixPath(rel)
    if pure.suffix != ".py":
        return False
    if any(part in EXCLUDED_DIRS for part in pure.parts):
        return False
    return (
        pure.name.startswith("test_")
        or pure.name.endswith("_test.py")
        or "tests" in pure.parts[:-1]
    )


def _in_test_scope(rel: str, scope: IntegrityScope, exclude: Sequence[str]) -> bool:
    if not _is_test_file(rel):
        return False
    combined_exempt = (*scope.exempt_paths, *exclude)
    if _matches_any(rel, combined_exempt):
        return False
    return not (scope.include and not _matches_any(rel, scope.include))


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BaseRefError(f"git command failed: {exc}") from exc


def _validate_base_ref(repo: Path, base_ref: str) -> str:
    if not base_ref or base_ref.startswith("-") or not BASE_REF_RE.fullmatch(base_ref):
        raise BaseRefError(f"invalid --base-ref value: {base_ref!r}")
    probe = _run_git(repo, "rev-parse", "--verify", f"{base_ref}^" + "{commit}")
    if probe.returncode != 0:
        detail = probe.stderr.strip() or probe.stdout.strip() or "unknown ref or not a git repo"
        raise BaseRefError(f"cannot resolve --base-ref `{base_ref}`: {detail}")
    commit_sha = probe.stdout.strip().lower()
    if COMMIT_SHA_RE.fullmatch(commit_sha) is None:
        raise BaseRefError(
            f"cannot resolve --base-ref `{base_ref}` to a 40-char commit SHA: {commit_sha!r}"
        )
    return commit_sha


def _parse_diff_name_status(raw: str) -> dict[str, str]:
    tokens = [item for item in raw.split("\0") if item]
    changes: dict[str, str] = {}
    idx = 0
    while idx + 1 < len(tokens):
        status = tokens[idx]
        if status.startswith(("R", "C")) and idx + 2 < len(tokens):
            changes[tokens[idx + 2]] = status
            idx += 3
            continue
        changes[tokens[idx + 1]] = status
        idx += 2
    return changes


def check_base_ref(
    repo: Path,
    base_ref: str,
    scope: IntegrityScope,
    exclude: Sequence[str] = (),
    allow_reduction_reason: str = "",
    allow_fixture_change_reason: str = "",
) -> tuple[list[Violation], list[str]]:
    """Compare working tree against `base_ref` for test drops and protected fixture edits."""
    commit_sha = _validate_base_ref(repo, base_ref)
    violations: list[Violation] = []
    audit_logs: list[str] = []

    tree_res = _run_git(repo, "ls-tree", "-r", "--name-only", "-z", commit_sha)
    if tree_res.returncode != 0:
        raise BaseRefError(f"git ls-tree failed for `{base_ref}`: {tree_res.stderr.strip()}")
    base_files = {item for item in tree_res.stdout.split("\0") if item}

    diff_res = _run_git(repo, "diff", "--name-status", "--no-renames", "-z", commit_sha, "--")
    if diff_res.returncode != 0:
        raise BaseRefError(f"git diff failed for `{base_ref}`: {diff_res.stderr.strip()}")
    changed_map = _parse_diff_name_status(diff_res.stdout)

    untracked_res = _run_git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    if untracked_res.returncode != 0:
        raise BaseRefError(f"git ls-files failed: {untracked_res.stderr.strip()}")
    for rel in untracked_res.stdout.split("\0"):
        if rel and rel not in changed_map:
            changed_map[rel] = "?"

    # 1. Opt-in Tests as Data check.
    cleaned_fixture_reason = _clean_justification(allow_fixture_change_reason)
    fixture_allowed = len(cleaned_fixture_reason) >= MIN_JUSTIFICATION_LEN
    if scope.protected_fixtures:
        for rel in sorted(changed_map):
            if not _matches_any(rel, scope.protected_fixtures):
                continue
            status = changed_map[rel]
            action = {"A": "added", "M": "modified", "D": "deleted", "?": "added"}.get(
                status[:1], "modified"
            )
            if fixture_allowed:
                audit_logs.append(
                    f"AUDIT EXCEPTION [tests-as-data-modified] {rel} ({action}): "
                    f"{cleaned_fixture_reason}"
                )
            else:
                detail = (
                    f"protected fixture {action} without --allow-fixture-change-reason "
                    f"(>= {MIN_JUSTIFICATION_LEN} chars)"
                )
                violations.append(Violation(rel, 1, "tests-as-data-modified", detail))

    # 2. Removed test files.
    cleaned_cli_reduction = _clean_justification(allow_reduction_reason)
    cli_reduction_allowed = len(cleaned_cli_reduction) >= MIN_JUSTIFICATION_LEN
    removed_tests = sorted(
        rel
        for rel in base_files
        if _in_test_scope(rel, scope, exclude) and not (repo / rel).is_file()
    )
    for rel in removed_tests:
        if cli_reduction_allowed:
            audit_logs.append(f"AUDIT EXCEPTION [test-file-removed] {rel}: {cleaned_cli_reduction}")
        else:
            violations.append(
                Violation(
                    rel,
                    1,
                    "test-file-removed",
                    f"test file removed compared to {base_ref}",
                )
            )

    # 3. Net test count regression across changed/added/removed test files.
    candidate_tests = sorted(
        {
            rel
            for rel in (*changed_map.keys(), *removed_tests)
            if _in_test_scope(rel, scope, exclude)
        }
    )
    deltas: list[TestDelta] = []
    file_reasons: dict[str, str] = {}
    for rel in candidate_tests:
        base_count = 0
        if rel in base_files:
            show_res = _run_git(repo, "show", f"{commit_sha}:{rel}")
            if show_res.returncode == 0:
                base_count = count_test_functions(show_res.stdout)
        current_count = 0
        disk_path = repo / rel
        if disk_path.is_file():
            current_src = disk_path.read_text(encoding="utf-8-sig", errors="replace")
            current_count = count_test_functions(current_src)
            inline_reason = _extract_allow_reduction_reason(current_src)
            if inline_reason:
                file_reasons[rel] = inline_reason
        deltas.append(TestDelta(path=rel, base_count=base_count, current_count=current_count))

    total_base = sum(item.base_count for item in deltas)
    total_current = sum(item.current_count for item in deltas)
    total_delta = total_current - total_base
    if total_delta < 0:
        unapproved_removed = bool(removed_tests) and not cli_reduction_allowed
        dropped_files = [item for item in deltas if item.delta < 0]
        all_files_inline_allowed = (
            not unapproved_removed
            and bool(dropped_files)
            and all(
                len(file_reasons.get(item.path, "")) >= MIN_JUSTIFICATION_LEN
                for item in dropped_files
            )
        )
        if cli_reduction_allowed:
            audit_logs.append(
                f"AUDIT EXCEPTION [test-count-regression] total {total_base} -> {total_current} "
                f"({total_delta:+d}): {cleaned_cli_reduction}"
            )
        elif all_files_inline_allowed:
            summary = "; ".join(f"{item.path}: {file_reasons[item.path]}" for item in dropped_files)
            audit_logs.append(
                f"AUDIT EXCEPTION [test-count-regression] total {total_base} -> {total_current} "
                f"({total_delta:+d}): {summary}"
            )
        else:
            for item in dropped_files:
                violations.append(
                    Violation(
                        item.path,
                        1,
                        "test-count-regression",
                        f"test count dropped {item.base_count} -> {item.current_count} "
                        f"({item.delta:+d}); total {total_base} -> {total_current} "
                        f"({total_delta:+d})",
                    )
                )

    return violations, audit_logs


def _scan_files(files: Sequence[tuple[Path, str]]) -> list[Violation]:
    violations: list[Violation] = []
    for path, rel in files:
        source = path.read_text(encoding="utf-8-sig", errors="replace")
        violations.extend(check_source(source, rel))
    return violations


def build_parser() -> argparse.ArgumentParser:
    parser = _StdoutArgumentParser(
        description="Check test integrity: unjustified skips/xfail/noqa/type:ignore and test drops."
    )
    parser.add_argument("paths", nargs="*", help=f"folders or files (default: {DEFAULT_TARGET})")
    parser.add_argument("--config", default=None, metavar="PATH", help="explicit TOML config path")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="repository-relative glob to skip (repeatable)",
    )
    parser.add_argument("--base-ref", default=None, metavar="REF", help="Git base ref to compare")
    parser.add_argument(
        "--protected-fixtures",
        action="append",
        default=[],
        metavar="GLOB",
        help="opt-in Tests as Data protected fixture glob (repeatable)",
    )
    parser.add_argument(
        "--allow-reduction-reason",
        default="",
        metavar="TEXT",
        help="auditable reason (>= 10 chars) for legitimate test reduction or removal",
    )
    parser.add_argument(
        "--allow-fixture-change-reason",
        default="",
        metavar="TEXT",
        help="auditable reason (>= 10 chars) for intentional protected fixture updates",
    )
    return parser


def main(argv: Sequence[str] | None = None, root: Path | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    repo = find_root() if root is None else root
    config_path = Path(str(args.config)) if args.config else None
    try:
        loaded_scope = load_scope(repo, config_path=config_path)
    except ConfigScopeError as exc:
        print(f"HARNESS CONFIG INVALID: {exc}")
        return 2

    extra_fixtures = tuple(str(item) for item in args.protected_fixtures)
    scope = IntegrityScope(
        include=loaded_scope.include,
        exempt_paths=loaded_scope.exempt_paths,
        protected_fixtures=(*loaded_scope.protected_fixtures, *extra_fixtures),
    )
    raw_paths: list[str] = [str(item) for item in args.paths]
    cli_exclude: tuple[str, ...] = tuple(str(item) for item in args.exclude)
    combined_exempt = (*scope.exempt_paths, *cli_exclude)

    targets: list[Path] = []
    for raw in raw_paths:
        candidate = Path(raw)
        candidate = candidate if candidate.is_absolute() else repo / candidate
        if not candidate.exists():
            print(f"ERROR: path does not exist: {raw}")
            return 2
        targets.append(candidate)

    files: list[tuple[Path, str]] = []
    if targets:
        for target in targets:
            for path in iter_python_files(target):
                rel = _relative(path, repo)
                if not _matches_any(rel, combined_exempt):
                    files.append((path, rel))
    elif scope.include:
        roots = _static_roots(repo, scope.include)
        scan_roots = [repo] if roots is None else roots
        for scan_root in scan_roots:
            for path in iter_python_files(scan_root):
                rel = _relative(path, repo)
                if _matches_any(rel, scope.include) and not _matches_any(rel, combined_exempt):
                    files.append((path, rel))
    else:
        default = repo / DEFAULT_TARGET
        test_dirs = [default] if default.is_dir() else _discover_test_dirs(repo)
        for test_dir in test_dirs:
            for path in iter_python_files(test_dir):
                rel = _relative(path, repo)
                if not _matches_any(rel, combined_exempt):
                    files.append((path, rel))

    violations = _scan_files(files)
    audit_logs: list[str] = []

    if args.base_ref is not None:
        try:
            diff_violations, diff_audits = check_base_ref(
                repo=repo,
                base_ref=str(args.base_ref),
                scope=scope,
                exclude=cli_exclude,
                allow_reduction_reason=str(args.allow_reduction_reason),
                allow_fixture_change_reason=str(args.allow_fixture_change_reason),
            )
        except BaseRefError as exc:
            print(f"ERROR: {exc}")
            return 2
        violations.extend(diff_violations)
        audit_logs.extend(diff_audits)

    for entry in audit_logs:
        print(entry)

    if not violations:
        print("TEST INTEGRITY PASSED")
        return 0

    print(f"TEST INTEGRITY FAILED: {len(violations)} violation(s)")
    for violation in violations:
        print(f"  {violation.render()}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
