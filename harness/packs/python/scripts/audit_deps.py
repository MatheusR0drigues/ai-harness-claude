"""Gate: audit every locked dependency (uv.lock) for known vulnerabilities with pip-audit.

Steps: `uv export --frozen` writes the exact locked versions to a temporary requirements file,
then `uv run --frozen pip-audit -r <file> --no-deps --disable-pip` checks them against the
public vulnerability data. The project declares pip-audit as an exactly pinned dev dependency
(`uv add --dev pip-audit==<version>`).

This gate needs the network. Offline it FAILS with a clear message; it is never skipped.
Stdlib only: runs as `python harness/packs/python/scripts/audit_deps.py` from the repository
root (or any folder below it).

Exit code: 0 when no known vulnerability is found, 1 otherwise (including offline, missing
tools and `uv export` errors), 2 on usage errors.
"""

from __future__ import annotations

import argparse
import json
import re

# Bandit B404: runs uv with fixed argument lists (no shell).
import subprocess  # nosec B404
import sys
import tempfile
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

OK_BANNER = "DEPENDENCY AUDIT OK"
FAIL_BANNER = "DEPENDENCY AUDIT FAILED"
CONFIG_INVALID_BANNER = "HARNESS CONFIG INVALID"
DOTDIR_CONFIG_FILE = ".harness/config.toml"
CONFIG_FILE = "harness.toml"
ROOT_MARKERS = (DOTDIR_CONFIG_FILE, CONFIG_FILE, ".git")
AUDIT_KEYS = frozenset({"exceptions"})
AUDIT_EXCEPTION_KEYS = frozenset(
    {"id", "reason", "expires_at", "package", "only_when_unfixed", "adr"}
)
AUDIT_EXCEPTION_REQUIRED = ("id", "reason", "expires_at")
AUDIT_ID_RE = re.compile(
    r"^(?:CVE-\d{4}-\d{4,}|GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}|PYSEC-\d{4}-\d+)$"
)
AUDIT_PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
AUDIT_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
AUDIT_MIN_REASON_LEN = 10
AUDIT_ADR_PREFIX = "docs/adr/"
MAX_WAIVER_DAYS = 90
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_PEP503_RE = re.compile(r"[-_.]+")
EXPORT_TIMEOUT = 120
AUDIT_TIMEOUT = 280
NETWORK_MARKERS = (
    "ConnectionError",
    "Max retries exceeded",
    "NameResolutionError",
    "getaddrinfo failed",
    "Temporary failure in name resolution",
    "timed out",
)
MISSING_TOOL_MARKERS = (
    "Failed to spawn",
    "No such file or directory",
    "program not found",
)
OFFLINE_HINT = (
    "pip-audit could not reach the vulnerability service: re-run when online "
    "(this gate is never skipped)."
)
MISSING_TOOL_HINT = (
    "pip-audit (or uv) is not available in the project environment: add it with an exact pin "
    "(`uv add --dev pip-audit==<version>`) and run `uv sync`."
)
EXPORT_HINT = "`uv export --frozen` failed: check that uv.lock exists and is current (`uv lock`)."


class AuditConfigError(ValueError):
    """Audit exception configuration in .harness/config.toml or harness.toml is invalid."""


class AuditReportError(ValueError):
    """pip-audit JSON output is missing, malformed, or does not match the expected schema."""


@dataclass(frozen=True, slots=True)
class AuditException:
    id: str
    reason: str
    expires_at: date
    package: str = ""
    only_when_unfixed: bool = True
    adr: str = ""


@dataclass(frozen=True, slots=True)
class ReportedVulnerability:
    package: str
    version: str
    vuln_id: str
    aliases: tuple[str, ...]
    fix_versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AppliedException:
    exception: AuditException
    package: str
    version: str
    vuln_id: str


@dataclass(frozen=True, slots=True)
class FixedViolation:
    exception: AuditException
    vulnerability: ReportedVulnerability


@dataclass(frozen=True, slots=True)
class AuditEvaluation:
    applied: tuple[AppliedException, ...]
    stale: tuple[AuditException, ...]
    uncovered: tuple[ReportedVulnerability, ...]
    fixed_violations: tuple[FixedViolation, ...]


@dataclass(frozen=True, slots=True)
class Completed:
    returncode: int
    output: str


Runner = Callable[[Sequence[str]], Completed]


def _resolve_config(repo: Path) -> Path | None:
    dotdir = repo / DOTDIR_CONFIG_FILE
    if dotdir.is_file():
        return dotdir
    legacy = repo / CONFIG_FILE
    if legacy.is_file():
        return legacy
    return None


def _validate_adr(raw: object, index: int) -> str:
    where = f"audit.exceptions[{index}].adr"
    if not isinstance(raw, str) or not raw:
        raise AuditConfigError(
            f"{where} must be a non-empty relative path under {AUDIT_ADR_PREFIX}"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise AuditConfigError(f"{where} must not contain control characters")
    if "\\" in raw or raw.startswith("/") or _DRIVE_PREFIX_RE.match(raw) is not None:
        raise AuditConfigError(f"{where} must be a relative POSIX path under {AUDIT_ADR_PREFIX}")
    if not raw.startswith(AUDIT_ADR_PREFIX):
        raise AuditConfigError(f"{where} must start with {AUDIT_ADR_PREFIX}")
    parts = raw.split("/")
    if len(parts) < 3 or any(part in ("", ".", "..") for part in parts):
        raise AuditConfigError(f"{where} must point to a file inside {AUDIT_ADR_PREFIX}")
    return raw


def _parse_exception(item: object, index: int, seen_ids: set[str]) -> AuditException:
    where = f"audit.exceptions[{index}]"
    if not isinstance(item, dict):
        raise AuditConfigError(f"{where} must be a table")
    entry = cast(dict[str, object], item)
    unknown = sorted(set(entry) - AUDIT_EXCEPTION_KEYS)
    if unknown:
        raise AuditConfigError(f"{where} has unknown key(s): {', '.join(unknown)}")
    missing = [key for key in AUDIT_EXCEPTION_REQUIRED if key not in entry]
    if missing:
        raise AuditConfigError(f"{where} is missing required key(s): {', '.join(missing)}")

    raw_id = entry["id"]
    if not isinstance(raw_id, str) or AUDIT_ID_RE.fullmatch(raw_id) is None:
        raise AuditConfigError(
            f"{where}.id must match CVE-YYYY-NNNN+, GHSA-xxxx-xxxx-xxxx, or PYSEC-YYYY-N+"
        )
    norm_id = raw_id.casefold()
    if norm_id in seen_ids:
        raise AuditConfigError(f"duplicate audit exception id `{raw_id}`")
    seen_ids.add(norm_id)

    raw_reason = entry["reason"]
    if not isinstance(raw_reason, str) or len(raw_reason.strip()) < AUDIT_MIN_REASON_LEN:
        raise AuditConfigError(
            f"{where}.reason must be a string with at least {AUDIT_MIN_REASON_LEN} characters"
        )

    raw_expires = entry["expires_at"]
    if not isinstance(raw_expires, str) or AUDIT_DATE_RE.fullmatch(raw_expires) is None:
        raise AuditConfigError(f"{where}.expires_at must be an ISO date string YYYY-MM-DD")
    try:
        expires_at = date.fromisoformat(raw_expires)
    except ValueError as exc:
        raise AuditConfigError(
            f"{where}.expires_at is not a valid calendar date: {raw_expires}"
        ) from exc

    package = ""
    if "package" in entry:
        raw_package = entry["package"]
        if not isinstance(raw_package, str) or AUDIT_PACKAGE_RE.fullmatch(raw_package) is None:
            raise AuditConfigError(f"{where}.package must be a valid package name")
        package = raw_package

    only_when_unfixed = True
    if "only_when_unfixed" in entry:
        raw_unfixed = entry["only_when_unfixed"]
        if not isinstance(raw_unfixed, bool):
            raise AuditConfigError(f"{where}.only_when_unfixed must be a boolean")
        only_when_unfixed = raw_unfixed

    adr = _validate_adr(entry["adr"], index) if "adr" in entry else ""

    return AuditException(
        id=raw_id,
        reason=raw_reason.strip(),
        expires_at=expires_at,
        package=package,
        only_when_unfixed=only_when_unfixed,
        adr=adr,
    )


def load_exceptions(repo: Path) -> tuple[AuditException, ...]:
    """Load and validate [[audit.exceptions]] from .harness/config.toml or harness.toml."""
    cfg_path = _resolve_config(repo)
    if cfg_path is None:
        return ()
    try:
        raw_text = cfg_path.read_bytes().decode("utf-8-sig")
        data = tomllib.loads(raw_text)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise AuditConfigError(f"{cfg_path.as_posix()} is not valid TOML: {exc}") from exc

    if "audit" not in data:
        return ()
    raw_audit = data["audit"]
    if not isinstance(raw_audit, dict):
        raise AuditConfigError("section [audit] must be a table")
    audit_table = cast(dict[str, object], raw_audit)
    unknown = sorted(set(audit_table) - AUDIT_KEYS)
    if unknown:
        raise AuditConfigError(f"section [audit] has unknown key(s): {', '.join(unknown)}")
    if "exceptions" not in audit_table:
        return ()

    raw_exceptions = audit_table["exceptions"]
    if not isinstance(raw_exceptions, list):
        raise AuditConfigError("[audit].exceptions must be an array of tables")
    exceptions_list = cast(list[object], raw_exceptions)
    seen_ids: set[str] = set()
    return tuple(_parse_exception(item, i, seen_ids) for i, item in enumerate(exceptions_list))


def validate_exception_dates(
    exceptions: Sequence[AuditException],
    today: date,
) -> tuple[tuple[AuditException, ...], tuple[AuditException, ...]]:
    """Return (expired, over_limit) exceptions checked against `today`."""
    expired = tuple(exc for exc in exceptions if exc.expires_at < today)
    over_limit = tuple(exc for exc in exceptions if (exc.expires_at - today).days > MAX_WAIVER_DAYS)
    return expired, over_limit


def _format_date_failures(
    expired: Sequence[AuditException],
    over_limit: Sequence[AuditException],
) -> str:
    lines: list[str] = []
    if expired:
        lines.append(f"{FAIL_BANNER}: expired audit exception(s); remove or renew before running:")
        for exc in expired:
            lines.append(f"- {exc.id} (expires_at={exc.expires_at.isoformat()})")
    if over_limit:
        lines.append(
            f"{FAIL_BANNER}: audit exception(s) exceed maximum validity of {MAX_WAIVER_DAYS} days:"
        )
        for exc in over_limit:
            lines.append(
                f"- {exc.id} (expires_at={exc.expires_at.isoformat()}, max={MAX_WAIVER_DAYS} days)"
            )
    return "\n".join(lines)


def find_root(start: Path | None = None) -> Path:
    """Closest folder at or above `start` (default: cwd) holding harness.toml or .git."""
    origin = (Path.cwd() if start is None else start).resolve()
    for candidate in (origin, *origin.parents):
        if any((candidate / marker).exists() for marker in ROOT_MARKERS):
            return candidate
    return origin


def subprocess_runner(root: Path) -> Runner:
    """Real runner: argv lists only, cwd = repository root, bounded by a timeout."""

    def run(command: Sequence[str]) -> Completed:
        timeout = AUDIT_TIMEOUT if "pip-audit" in command else EXPORT_TIMEOUT
        try:
            # Bandit B603: argv is built from constants and a temporary file path.
            done = subprocess.run(  # nosec B603
                list(command),
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout,
            )
        except FileNotFoundError:
            return Completed(127, f"{command[0]}: program not found")
        except subprocess.TimeoutExpired:
            return Completed(124, f"{command[0]}: timed out after {timeout}s")
        return Completed(done.returncode, done.stdout + done.stderr)

    return run


def export_command(target: Path) -> list[str]:
    return [
        "uv",
        "export",
        "--frozen",
        "--all-groups",
        "--no-hashes",
        "--no-emit-project",
        "--output-file",
        str(target),
    ]


def audit_command(requirements: Path) -> list[str]:
    return [
        "uv",
        "run",
        "--frozen",
        "pip-audit",
        "--requirement",
        str(requirements),
        "--no-deps",  # the export already lists every transitive package, pinned
        "--disable-pip",
        "--progress-spinner",
        "off",
    ]


def audit_json_command(requirements: Path, output_json: Path) -> list[str]:
    """Fixed argv for JSON pip-audit output; never interpolates TOML exception values."""
    return [
        "uv",
        "run",
        "--frozen",
        "pip-audit",
        "--requirement",
        str(requirements),
        "--no-deps",
        "--disable-pip",
        "--progress-spinner",
        "off",
        "--format",
        "json",
        "--aliases",
        "--output",
        str(output_json),
    ]


def normalize_package(name: str) -> str:
    """Normalize a Python package name per PEP 503."""
    return _PEP503_RE.sub("-", name).lower()


def _require_str_list(raw: object, context: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise AuditReportError(f"{context} must be a list")
    items = cast(list[object], raw)
    result: list[str] = []
    for idx, item in enumerate(items):
        if not isinstance(item, str):
            raise AuditReportError(f"{context}[{idx}] must be a string")
        result.append(item)
    return tuple(result)


def parse_pip_audit_json(path: Path) -> tuple[ReportedVulnerability, ...]:
    """Read and strictly validate a pip-audit JSON report file."""
    try:
        raw_text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AuditReportError(f"cannot read {path.name}: {exc}") from exc
    if not raw_text.strip():
        raise AuditReportError(f"{path.name} is empty")
    try:
        payload: object = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AuditReportError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise AuditReportError("JSON root must be an object")
    root_obj = cast(dict[str, object], payload)
    if "dependencies" not in root_obj:
        raise AuditReportError("missing `dependencies` list in JSON report")
    raw_deps = root_obj["dependencies"]
    if not isinstance(raw_deps, list):
        raise AuditReportError("`dependencies` must be a list")
    deps_list = cast(list[object], raw_deps)

    vulnerabilities: list[ReportedVulnerability] = []
    for dep_idx, raw_dep in enumerate(deps_list):
        dep_ctx = f"dependencies[{dep_idx}]"
        if not isinstance(raw_dep, dict):
            raise AuditReportError(f"{dep_ctx} must be an object")
        dep = cast(dict[str, object], raw_dep)
        name = dep.get("name")
        version = dep.get("version")
        if not isinstance(name, str) or not name.strip():
            raise AuditReportError(f"{dep_ctx}.name must be a non-empty string")
        if not isinstance(version, str) or not version.strip():
            raise AuditReportError(f"{dep_ctx}.version must be a non-empty string")
        if "vulns" not in dep:
            raise AuditReportError(f"{dep_ctx}.vulns is missing")
        raw_vulns = dep["vulns"]
        if not isinstance(raw_vulns, list):
            raise AuditReportError(f"{dep_ctx}.vulns must be a list")
        vulns_list = cast(list[object], raw_vulns)
        for v_idx, raw_vuln in enumerate(vulns_list):
            v_ctx = f"{dep_ctx}.vulns[{v_idx}]"
            if not isinstance(raw_vuln, dict):
                raise AuditReportError(f"{v_ctx} must be an object")
            vuln = cast(dict[str, object], raw_vuln)
            vuln_id = vuln.get("id")
            if not isinstance(vuln_id, str) or not vuln_id.strip():
                raise AuditReportError(f"{v_ctx}.id must be a non-empty string")
            if "fix_versions" not in vuln:
                raise AuditReportError(f"{v_ctx}.fix_versions is missing")
            fix_versions = _require_str_list(vuln["fix_versions"], f"{v_ctx}.fix_versions")
            aliases = (
                _require_str_list(vuln["aliases"], f"{v_ctx}.aliases") if "aliases" in vuln else ()
            )
            vulnerabilities.append(
                ReportedVulnerability(
                    package=name,
                    version=version,
                    vuln_id=vuln_id,
                    aliases=aliases,
                    fix_versions=fix_versions,
                )
            )
    return tuple(vulnerabilities)


def evaluate_vulnerabilities(
    vulnerabilities: Sequence[ReportedVulnerability],
    exceptions: Sequence[AuditException],
) -> AuditEvaluation:
    """Match reported vulnerabilities against active waivers with fail-closed overlap precedence."""
    used_indices: set[int] = set()
    applied: list[AppliedException] = []
    uncovered: list[ReportedVulnerability] = []
    fixed_violations: list[FixedViolation] = []

    for vuln in vulnerabilities:
        candidate_ids = {
            raw.strip().casefold() for raw in (vuln.vuln_id, *vuln.aliases) if raw.strip()
        }
        norm_pkg = normalize_package(vuln.package)
        matching: list[tuple[int, AuditException]] = []
        for idx, exc in enumerate(exceptions):
            if exc.id.casefold() not in candidate_ids:
                continue
            if exc.package and normalize_package(exc.package) != norm_pkg:
                continue
            matching.append((idx, exc))

        if not matching:
            uncovered.append(vuln)
            continue

        for idx, _ in matching:
            used_indices.add(idx)

        if vuln.fix_versions:
            blocking = [exc for _, exc in matching if exc.only_when_unfixed]
            if blocking:
                for exc in blocking:
                    fixed_violations.append(FixedViolation(exception=exc, vulnerability=vuln))
                continue

        for _, exc in matching:
            applied.append(
                AppliedException(
                    exception=exc,
                    package=vuln.package,
                    version=vuln.version,
                    vuln_id=vuln.vuln_id,
                )
            )

    stale = tuple(exc for idx, exc in enumerate(exceptions) if idx not in used_indices)
    return AuditEvaluation(
        applied=tuple(applied),
        stale=stale,
        uncovered=tuple(uncovered),
        fixed_violations=tuple(fixed_violations),
    )


def _format_exception_line(exc: AuditException) -> str:
    sanitized_reason = " ".join(exc.reason.split())
    if exc.package:
        return (
            f"AUDIT EXCEPTION: id={exc.id} package={exc.package} "
            f"expires_at={exc.expires_at.isoformat()} reason={sanitized_reason}"
        )
    return (
        f"AUDIT EXCEPTION: id={exc.id} expires_at={exc.expires_at.isoformat()} "
        f"reason={sanitized_reason}"
    )


def _format_stale_line(exc: AuditException) -> str:
    return (
        f"AUDIT EXCEPTION STALE: id={exc.id} expires_at={exc.expires_at.isoformat()} "
        "not matched in current uv.lock; remove obsolete exception"
    )


def _format_evaluation_report(evaluation: AuditEvaluation) -> tuple[bool, str]:
    lines: list[str] = []
    seen_applied: set[str] = set()
    for item in evaluation.applied:
        key = item.exception.id.casefold()
        if key not in seen_applied:
            seen_applied.add(key)
            lines.append(_format_exception_line(item.exception))
    for exc in evaluation.stale:
        lines.append(_format_stale_line(exc))

    if evaluation.fixed_violations or evaluation.uncovered:
        if evaluation.fixed_violations:
            lines.append(
                f"{FAIL_BANNER}: fixed version(s) available for waived vulnerability; "
                "upgrade each package to a fixed version with an exact pin and remove the "
                "obsolete waiver:"
            )
            for fv in evaluation.fixed_violations:
                fixes = ", ".join(fv.vulnerability.fix_versions)
                lines.append(
                    f"- id={fv.exception.id} package={fv.vulnerability.package} "
                    f"version={fv.vulnerability.version} fix_versions={fixes}"
                )
        if evaluation.uncovered:
            lines.append(
                f"{FAIL_BANNER}: known vulnerabilities in locked dependencies; upgrade each "
                "package to a fixed version with an exact pin:"
            )
            for vuln in evaluation.uncovered:
                fixes = ", ".join(vuln.fix_versions) if vuln.fix_versions else "none"
                lines.append(
                    f"- package={vuln.package} version={vuln.version} "
                    f"vuln_id={vuln.vuln_id} fix_versions={fixes}"
                )
        return False, "\n".join(lines)

    if evaluation.applied:
        lines.append(f"{OK_BANNER}: all vulnerabilities covered by active audit exceptions")
    else:
        lines.append(f"{OK_BANNER}: No known vulnerabilities found")
    return True, "\n".join(lines)


def is_network_error(output: str) -> bool:
    return any(marker in output for marker in NETWORK_MARKERS)


def is_missing_tool(output: str) -> bool:
    return any(marker in output for marker in MISSING_TOOL_MARKERS)


def _audit_with_exceptions(
    runner: Runner,
    workdir: Path,
    requirements: Path,
    exceptions: Sequence[AuditException],
    today: date | None,
) -> tuple[bool, str]:
    check_date = date.today() if today is None else today
    expired, over_limit = validate_exception_dates(exceptions, check_date)
    if expired or over_limit:
        return False, _format_date_failures(expired, over_limit)

    exported = runner(export_command(requirements))
    if exported.returncode != 0:
        output = exported.output.strip()
        hint = MISSING_TOOL_HINT if is_missing_tool(output) else EXPORT_HINT
        return False, f"{FAIL_BANNER}: {hint}\n{output[-2000:]}"

    report_json = workdir / "pip-audit-report.json"
    result = runner(audit_json_command(requirements, report_json))
    output = result.output.strip()
    if is_network_error(output):
        return False, f"{FAIL_BANNER}: {OFFLINE_HINT}\n{output[-2000:]}"
    if is_missing_tool(output):
        return False, f"{FAIL_BANNER}: {MISSING_TOOL_HINT}\n{output[-2000:]}"
    if result.returncode not in (0, 1):
        detail = f"\n{output[-2000:]}" if output else ""
        return (
            False,
            f"{FAIL_BANNER}: pip-audit JSON report is missing or invalid "
            f"(exit code {result.returncode}){detail}",
        )
    try:
        vulnerabilities = parse_pip_audit_json(report_json)
    except AuditReportError as exc:
        detail = f"\n{output[-2000:]}" if output else ""
        return False, f"{FAIL_BANNER}: pip-audit JSON report is missing or invalid: {exc}{detail}"

    if result.returncode == 1 and len(vulnerabilities) == 0:
        detail = f"\n{output[-2000:]}" if output else ""
        return (
            False,
            f"{FAIL_BANNER}: pip-audit JSON report is missing or invalid: "
            f"exit code 1 reported no vulnerabilities{detail}",
        )

    evaluation = evaluate_vulnerabilities(vulnerabilities, exceptions)
    return _format_evaluation_report(evaluation)


def audit(
    runner: Runner,
    workdir: Path,
    *,
    exceptions: Sequence[AuditException] = (),
    today: date | None = None,
) -> tuple[bool, str]:
    """Run export + audit through `runner`; return (ok, report)."""
    requirements = workdir / "requirements-locked.txt"
    if exceptions:
        return _audit_with_exceptions(runner, workdir, requirements, exceptions, today)

    exported = runner(export_command(requirements))
    if exported.returncode != 0:
        output = exported.output.strip()
        hint = MISSING_TOOL_HINT if is_missing_tool(output) else EXPORT_HINT
        return False, f"{FAIL_BANNER}: {hint}\n{output[-2000:]}"
    result = runner(audit_command(requirements))
    output = result.output.strip()
    if result.returncode == 0:
        summary = output.splitlines()[-1] if output else ""
        return True, f"{OK_BANNER}: {summary}".rstrip()
    if is_network_error(output):
        return False, f"{FAIL_BANNER}: {OFFLINE_HINT}\n{output[-2000:]}"
    if is_missing_tool(output):
        return False, f"{FAIL_BANNER}: {MISSING_TOOL_HINT}\n{output[-2000:]}"
    return False, (
        f"{FAIL_BANNER}: known vulnerabilities in locked dependencies; upgrade each package "
        f"to a fixed version with an exact pin\n{output}"
    )


def main(
    argv: Sequence[str] | None = None,
    root: Path | None = None,
    *,
    runner: Runner | None = None,
    today: date | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Audit the dependencies locked in uv.lock.")
    parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    repo = find_root() if root is None else root
    try:
        exceptions = load_exceptions(repo)
    except AuditConfigError as exc:
        print(f"{CONFIG_INVALID_BANNER}: {exc}")
        return 2
    if not (repo / "uv.lock").is_file():
        print(f"{FAIL_BANNER}: uv.lock not found in {repo.as_posix()}; run `uv lock`.")
        return 1
    run = subprocess_runner(repo) if runner is None else runner
    with tempfile.TemporaryDirectory() as tmp:
        ok, report = audit(run, Path(tmp), exceptions=exceptions, today=today)
    print(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
