"""Tests for the python pack scripts: audit_deps, check_test_determinism, verificar_comentarios."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

import audit_deps
import check_alembic_migrations
import check_test_determinism
import config
import pytest
import verificar_comentarios
import verify
from audit_deps import FAIL_BANNER, OK_BANNER, Completed, audit


class FakeRunner:
    """Replays canned results in order and records every command (no network, no uv)."""

    def __init__(self, *responses: Completed) -> None:
        self.responses = list(responses)
        self.calls: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> Completed:
        self.calls.append(list(command))
        return self.responses[len(self.calls) - 1]


class JsonFakeRunner(FakeRunner):
    """FakeRunner that optionally writes text to `--output` during pip-audit invocations."""

    def __init__(self, *responses: Completed, output_text: str | None = None) -> None:
        super().__init__(*responses)
        self.output_text = output_text

    def __call__(self, command: Sequence[str]) -> Completed:
        completed = super().__call__(command)
        if self.output_text is not None and "--output" in command:
            idx = list(command).index("--output")
            Path(command[idx + 1]).write_text(self.output_text, encoding="utf-8")
        return completed


def _pip_audit_json(dependencies: list[dict[str, object]]) -> str:
    return json.dumps({"dependencies": dependencies})


OK = Completed(0, "")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# audit_deps


def test_audit_passes_when_no_vulnerability(tmp_path: Path) -> None:
    runner = FakeRunner(OK, Completed(0, "No known vulnerabilities found"))

    ok, report = audit(runner, tmp_path)

    assert ok
    assert report == f"{OK_BANNER}: No known vulnerabilities found"
    assert runner.calls[0][:3] == ["uv", "export", "--frozen"]
    assert runner.calls[1][:4] == ["uv", "run", "--frozen", "pip-audit"]
    assert "--no-deps" in runner.calls[1]
    assert str(tmp_path / "requirements-locked.txt") in runner.calls[1]


def test_audit_fails_on_vulnerability(tmp_path: Path) -> None:
    runner = FakeRunner(OK, Completed(1, "demo-pkg 1.0.0 GHSA-xxxx-yyyy-zzzz 1.0.1"))

    ok, report = audit(runner, tmp_path)

    assert not ok
    assert report.startswith(f"{FAIL_BANNER}: known vulnerabilities")
    assert "GHSA-xxxx-yyyy-zzzz" in report


def test_audit_offline_fails_with_hint_instead_of_skipping(tmp_path: Path) -> None:
    offline = Completed(1, "requests.exceptions.ConnectionError: Max retries exceeded")

    ok, report = audit(FakeRunner(OK, offline), tmp_path)

    assert not ok
    assert audit_deps.OFFLINE_HINT in report


def test_audit_reports_missing_pip_audit(tmp_path: Path) -> None:
    missing = Completed(2, "error: Failed to spawn: `pip-audit`")

    ok, report = audit(FakeRunner(OK, missing), tmp_path)

    assert not ok
    assert "uv add --dev pip-audit==" in report


def test_audit_fails_when_export_fails(tmp_path: Path) -> None:
    runner = FakeRunner(Completed(2, "lockfile out of date"), OK)

    ok, report = audit(runner, tmp_path)

    assert not ok
    assert "uv export --frozen" in report
    assert len(runner.calls) == 1


def test_audit_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")

    assert audit_deps.main([], tmp_path, runner=FakeRunner(OK, Completed(0, "clean"))) == 0
    assert audit_deps.main([], tmp_path, runner=FakeRunner(OK, Completed(1, "vuln"))) == 1
    out = capsys.readouterr().out
    assert OK_BANNER in out
    assert FAIL_BANNER in out


def test_audit_main_fails_without_lockfile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()

    assert audit_deps.main([], tmp_path, runner=runner) == 1
    assert runner.calls == []
    assert "uv.lock" in capsys.readouterr().out


def test_subprocess_runner_reports_missing_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("uv")

    monkeypatch.setattr(subprocess, "run", missing)

    result = audit_deps.subprocess_runner(tmp_path)(["uv", "export"])

    assert result.returncode == 127
    assert audit_deps.is_missing_tool(result.output)


def test_subprocess_runner_reports_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(command: list[str], **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(subprocess, "run", slow)

    result = audit_deps.subprocess_runner(tmp_path)(["uv", "export"])

    assert result.returncode == 124
    assert audit_deps.is_network_error(result.output)


def _write_waiver_config(
    repo: Path,
    entries_toml: str,
    *,
    rel_path: str = ".harness/config.toml",
) -> Path:
    return write(repo / rel_path, entries_toml)


def test_audit_load_exceptions_required_and_optional_keys(tmp_path: Path) -> None:
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "No upstream fix yet"
expires_at = "2026-06-30"

[[audit.exceptions]]
id = "GHSA-abcd-1234-ef56"
reason = "Mitigated at gateway"
expires_at = "2026-07-15"
package = "Pillow"
only_when_unfixed = false
adr = "docs/adr/0072-audit-deps-waivers.md"
""",
    )

    exceptions = audit_deps.load_exceptions(tmp_path)

    assert isinstance(exceptions, tuple)
    assert len(exceptions) == 2

    first, second = exceptions
    assert isinstance(first.expires_at, date)
    assert first == audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="No upstream fix yet",
        expires_at=date(2026, 6, 30),
        package="",
        only_when_unfixed=True,
        adr="",
    )
    assert second == audit_deps.AuditException(
        id="GHSA-abcd-1234-ef56",
        reason="Mitigated at gateway",
        expires_at=date(2026, 7, 15),
        package="Pillow",
        only_when_unfixed=False,
        adr="docs/adr/0072-audit-deps-waivers.md",
    )


@pytest.mark.parametrize(
    "raw_config",
    [
        "[audit]\nunknown = true\n",
        'audit = "not-a-table"\n',
        '[audit]\nexceptions = "not-a-list"\n',
        '[audit]\nexceptions = ["not-a-table"]\n',
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\nextra = "x"\n'
        ),
        '[[audit.exceptions]]\nreason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n',
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\nexpires_at = "2026-06-30"\n',
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\nreason = "No upstream fix yet"\n',
        (
            '[[audit.exceptions]]\nid = 123\nreason = "No upstream fix yet"\n'
            'expires_at = "2026-06-30"\n'
        ),
        ('[[audit.exceptions]]\nid = "CVE-2026-137940"\nreason = 123\nexpires_at = "2026-06-30"\n'),
    ],
)
def test_audit_load_exceptions_invalid_schema_exits_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    raw_config: str,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(tmp_path, raw_config)
    runner = FakeRunner()

    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("vuln_id", "valid"),
    [
        ("CVE-2026-137940", True),
        ("CVE-2024-1234", True),
        ("GHSA-abcd-1234-ef56", True),
        ("PYSEC-2025-42", True),
        ("--ignore-vuln", False),
        ("-CVE-2026-1234", False),
        ("CVE-2026-1234 extra", False),
        (" CVE-2026-1234", False),
        ("cve-2026-1234", False),
        ("GHSA-ABCD-1234-EF56", False),
        ("pysec-2025-42", False),
        ("CVE-2026-1234\n", False),
        ("CVE-2026-1234\x00", False),
        ("CVE-2026-123", False),
        ("OSV-2026-1", False),
        ("", False),
    ],
)
def test_audit_exception_id_allowlist_and_injection_rejection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    vuln_id: str,
    valid: bool,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        (
            f"[[audit.exceptions]]\nid = {json.dumps(vuln_id)}\n"
            'reason = "No upstream fix yet"\nexpires_at = "2026-06-30"\n'
        ),
    )

    if valid:
        loaded = audit_deps.load_exceptions(tmp_path)
        assert len(loaded) == 1
        assert loaded[0].id == vuln_id
        return

    runner = FakeRunner()
    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("reason", "valid"),
    [
        ("", False),
        ("          ", False),
        ("too short", False),
        ("  123456789  ", False),
        ("1234567890", True),
        ("  1234567890  ", True),
    ],
)
def test_audit_exception_reason_min_length(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    reason: str,
    valid: bool,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            f"reason = {json.dumps(reason)}\n"
            'expires_at = "2026-06-30"\n'
        ),
    )

    if valid:
        loaded = audit_deps.load_exceptions(tmp_path)
        assert len(loaded) == 1
        return

    runner = FakeRunner()
    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("raw_expires_at", "valid"),
    [
        ('"2026-06-30"', True),
        ('"2026-02-30"', False),
        ('"2026-06-30T00:00:00Z"', False),
        ("2026-06-30", False),
        ("20260630", False),
        ("true", False),
    ],
)
def test_audit_exception_expires_at_iso_date_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    raw_expires_at: str,
    valid: bool,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\n'
            f"expires_at = {raw_expires_at}\n"
        ),
    )

    if valid:
        loaded = audit_deps.load_exceptions(tmp_path)
        assert len(loaded) == 1
        assert loaded[0].expires_at == date(2026, 6, 30)
        return

    runner = FakeRunner()
    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_audit_exception_duplicate_id_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "First waiver entry"
expires_at = "2026-06-30"

[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Duplicate waiver entry"
expires_at = "2026-07-15"
""",
    )
    runner = FakeRunner()

    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("extra_toml", "valid"),
    [
        ('package = "pillow"', True),
        ('package = "Pillow"', True),
        ('package = "foo_bar.baz-1"', True),
        ('package = ""', False),
        ('package = "-pillow"', False),
        ('package = "pillow extra"', False),
        ("only_when_unfixed = true", True),
        ("only_when_unfixed = false", True),
        ('only_when_unfixed = "true"', False),
        ("only_when_unfixed = 1", False),
        ('adr = "docs/adr/0072-audit-deps-waivers.md"', True),
        ('adr = "../etc/passwd"', False),
        ('adr = "docs/adr/../secret.md"', False),
        ('adr = "docs\\\\adr\\\\0001.md"', False),
        ('adr = "/docs/adr/0001.md"', False),
        ('adr = "docs/adr/"', False),
        ('adr = "other/0001.md"', False),
        ('adr = "docs/adr/0001\\n.md"', False),
        ('adr = "docs/adr/0001\\u0000.md"', False),
    ],
)
def test_audit_exception_optional_fields_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra_toml: str,
    valid: bool,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        (
            '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
            'reason = "No upstream fix yet"\n'
            'expires_at = "2026-06-30"\n'
            f"{extra_toml}\n"
        ),
    )

    if valid:
        loaded = audit_deps.load_exceptions(tmp_path)
        assert len(loaded) == 1
        return

    runner = FakeRunner()
    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_audit_load_exceptions_prefers_dotdir_config_and_keeps_legacy_behavior_when_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")

    assert audit_deps.load_exceptions(tmp_path) == ()

    runner_no_cfg = FakeRunner(OK, Completed(0, "No known vulnerabilities found"))
    code = audit_deps.main([], tmp_path, runner=runner_no_cfg, today=date(2026, 6, 1))
    assert code == 0
    assert OK_BANNER in capsys.readouterr().out
    assert runner_no_cfg.calls[1][:4] == ["uv", "run", "--frozen", "pip-audit"]
    assert "--format" not in runner_no_cfg.calls[1]

    write(tmp_path / "harness.toml", '[project]\nname = "demo"\n[audit]\nexceptions = []\n')
    assert audit_deps.load_exceptions(tmp_path) == ()

    runner_empty = FakeRunner(OK, Completed(0, "No known vulnerabilities found"))
    code = audit_deps.main([], tmp_path, runner=runner_empty, today=date(2026, 6, 1))
    assert code == 0
    assert "--format" not in runner_empty.calls[1]
    capsys.readouterr()

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2025-42"
reason = "Fallback legacy harness config"
expires_at = "2026-06-30"
""",
        rel_path="harness.toml",
    )
    fallback_loaded = audit_deps.load_exceptions(tmp_path)
    assert [exc.id for exc in fallback_loaded] == ["PYSEC-2025-42"]

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Dotdir config takes precedence"
expires_at = "2026-06-30"
""",
        rel_path=".harness/config.toml",
    )
    dotdir_loaded = audit_deps.load_exceptions(tmp_path)
    assert [exc.id for exc in dotdir_loaded] == ["CVE-2026-137940"]


@pytest.mark.parametrize("config_rel", [".harness/config.toml", "harness.toml"])
@pytest.mark.parametrize(
    "raw_bytes",
    [
        b"[audit]\nexceptions = [\n",
        b"\xff\xfe[audit]\n",
    ],
)
def test_audit_main_malformed_toml_or_invalid_utf8_exits_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    config_rel: str,
    raw_bytes: bytes,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    cfg_path = tmp_path / config_rel
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_bytes(raw_bytes)
    runner = FakeRunner()

    with pytest.raises(audit_deps.AuditConfigError):
        audit_deps.load_exceptions(tmp_path)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    assert code == 2
    assert runner.calls == []
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_audit_fails_before_subprocess_when_waiver_expired(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    exc_today = audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="Expires at end of today",
        expires_at=today,
    )
    assert audit_deps.validate_exception_dates((exc_today,), today) == ((), ())

    runner_today = FakeRunner(Completed(2, "lockfile out of date"))
    ok_today, _ = audit(runner_today, tmp_path, exceptions=(exc_today,), today=today)
    assert not ok_today
    assert len(runner_today.calls) == 1
    assert runner_today.calls[0][:3] == ["uv", "export", "--frozen"]

    exc_expired = audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="Expired yesterday",
        expires_at=today - timedelta(days=1),
    )
    assert audit_deps.validate_exception_dates((exc_expired,), today) == ((exc_expired,), ())

    runner_expired = FakeRunner()
    ok_expired, report_expired = audit(
        runner_expired, tmp_path, exceptions=(exc_expired,), today=today
    )
    assert not ok_expired
    assert runner_expired.calls == []
    assert "CVE-2026-137940" in report_expired
    assert "2026-05-31" in report_expired

    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "First expired waiver"
expires_at = "2026-05-31"

[[audit.exceptions]]
id = "PYSEC-2025-42"
reason = "Second expired waiver"
expires_at = "2026-05-01"
""",
    )
    runner_multi = FakeRunner()
    code = audit_deps.main([], tmp_path, runner=runner_multi, today=today)
    out = capsys.readouterr().out
    assert code == 1
    assert runner_multi.calls == []
    assert FAIL_BANNER in out
    assert "CVE-2026-137940" in out
    assert "2026-05-31" in out
    assert "PYSEC-2025-42" in out
    assert "2026-05-01" in out


def test_audit_fails_before_subprocess_when_waiver_exceeds_90_days(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    exc_90 = audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="Exactly 90 days validity",
        expires_at=today + timedelta(days=90),
    )
    assert exc_90.expires_at == date(2026, 8, 30)
    assert audit_deps.validate_exception_dates((exc_90,), today) == ((), ())

    runner_90 = FakeRunner(Completed(2, "lockfile out of date"))
    ok_90, _ = audit(runner_90, tmp_path, exceptions=(exc_90,), today=today)
    assert not ok_90
    assert len(runner_90.calls) == 1
    assert runner_90.calls[0][:3] == ["uv", "export", "--frozen"]

    exc_91 = audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="Exceeds 90 days validity",
        expires_at=today + timedelta(days=91),
    )
    assert exc_91.expires_at == date(2026, 8, 31)
    assert audit_deps.validate_exception_dates((exc_91,), today) == ((), (exc_91,))

    runner_91 = FakeRunner()
    ok_91, report_91 = audit(runner_91, tmp_path, exceptions=(exc_91,), today=today)
    assert not ok_91
    assert runner_91.calls == []
    assert "CVE-2026-137940" in report_91
    assert "2026-08-31" in report_91
    assert "90" in report_91

    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Exceeds maximum waiver validity"
expires_at = "2026-08-31"
""",
    )
    runner_main = FakeRunner()
    code = audit_deps.main([], tmp_path, runner=runner_main, today=today)
    out = capsys.readouterr().out
    assert code == 1
    assert runner_main.calls == []
    assert FAIL_BANNER in out
    assert "CVE-2026-137940" in out
    assert "2026-08-31" in out
    assert "90" in out


def test_audit_json_command_never_interpolates_waiver_values_in_argv(
    tmp_path: Path,
) -> None:
    req = tmp_path / "requirements-locked.txt"
    out_json = tmp_path / "pip-audit.json"
    assert audit_deps.audit_json_command(req, out_json) == [
        "uv",
        "run",
        "--frozen",
        "pip-audit",
        "--requirement",
        str(req),
        "--no-deps",
        "--disable-pip",
        "--progress-spinner",
        "off",
        "--format",
        "json",
        "--aliases",
        "--output",
        str(out_json),
    ]

    legacy_runner = FakeRunner(OK, Completed(0, "No known vulnerabilities found"))
    ok_legacy, _ = audit(legacy_runner, tmp_path, exceptions=(), today=date(2026, 6, 1))
    assert ok_legacy
    assert "--format" not in legacy_runner.calls[1]
    assert "--aliases" not in legacy_runner.calls[1]
    assert "--output" not in legacy_runner.calls[1]

    waiver = audit_deps.AuditException(
        id="CVE-2026-137940",
        reason="No upstream fix published yet",
        expires_at=date(2026, 6, 30),
        package="Pillow",
        adr="docs/adr/0072-audit-deps-waivers.md",
    )
    payload = _pip_audit_json(
        [
            {
                "name": "Pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            }
        ]
    )
    json_runner = JsonFakeRunner(OK, Completed(1, ""), output_text=payload)
    ok_json, _ = audit(json_runner, tmp_path, exceptions=(waiver,), today=date(2026, 6, 1))

    assert ok_json
    pip_cmd = json_runner.calls[1]
    assert "--format" in pip_cmd
    assert "json" in pip_cmd
    assert "--aliases" in pip_cmd
    assert "--output" in pip_cmd
    joined_cmd = " ".join(pip_cmd)
    for forbidden in (waiver.id, waiver.reason, waiver.package, waiver.adr):
        assert forbidden not in joined_cmd


def test_audit_fail_closed_on_missing_lock_export_tool_or_offline_with_waivers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "No upstream fix yet"
expires_at = "2026-06-30"
package = "pillow"
""",
    )

    no_lock_runner = FakeRunner()
    assert audit_deps.main([], tmp_path, runner=no_lock_runner, today=today) == 1
    assert no_lock_runner.calls == []
    assert "uv.lock" in capsys.readouterr().out

    write(tmp_path / "uv.lock", "version = 1\n")

    export_fail_runner = FakeRunner(Completed(2, "lockfile out of date"))
    assert audit_deps.main([], tmp_path, runner=export_fail_runner, today=today) == 1
    assert len(export_fail_runner.calls) == 1
    assert "uv export --frozen" in capsys.readouterr().out

    missing_tool_runner = JsonFakeRunner(
        OK,
        Completed(2, "error: Failed to spawn: `pip-audit`"),
        output_text=None,
    )
    assert audit_deps.main([], tmp_path, runner=missing_tool_runner, today=today) == 1
    assert audit_deps.MISSING_TOOL_HINT in capsys.readouterr().out

    offline_runner = JsonFakeRunner(
        OK,
        Completed(1, "requests.exceptions.ConnectionError: Max retries exceeded"),
        output_text=None,
    )
    assert audit_deps.main([], tmp_path, runner=offline_runner, today=today) == 1
    offline_out = capsys.readouterr().out
    assert audit_deps.OFFLINE_HINT in offline_out
    assert "JSON report is missing" not in offline_out


@pytest.mark.parametrize(
    ("returncode", "output_text"),
    [
        (0, None),
        (1, None),
        (0, ""),
        (1, "{not-valid-json"),
        (0, "[]"),
        (0, '{"dependencies": "not-a-list"}'),
        (
            1,
            json.dumps(
                {
                    "dependencies": [
                        {
                            "name": "pillow",
                            "version": "13.0.0",
                            "vulns": [{"fix_versions": []}],
                        }
                    ]
                }
            ),
        ),
        (
            1,
            json.dumps(
                {
                    "dependencies": [
                        {
                            "name": "pillow",
                            "version": "13.0.0",
                            "vulns": [{"id": "CVE-2026-137940", "fix_versions": "13.0.1"}],
                        }
                    ]
                }
            ),
        ),
        (2, json.dumps({"dependencies": []})),
        (
            1,
            json.dumps(
                {
                    "dependencies": [
                        {"name": "pillow", "version": "13.0.0", "vulns": []},
                    ]
                }
            ),
        ),
    ],
)
def test_audit_json_fail_closed_on_missing_empty_malformed_schema_or_rc_mismatch(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    returncode: int,
    output_text: str | None,
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "No upstream fix yet"
expires_at = "2026-06-30"
""",
    )
    runner = JsonFakeRunner(OK, Completed(returncode, "pip-audit error"), output_text=output_text)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    out = capsys.readouterr().out

    assert code == 1
    assert FAIL_BANNER in out


def test_audit_json_matching_aliases_pep503_package_and_partial_coverage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    write(tmp_path / "uv.lock", "version = 1\n")

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Waiver declared by CVE matching PYSEC alias"
expires_at = "2026-06-30"
package = "pillow"
""",
    )
    alias_payload = _pip_audit_json(
        [
            {
                "name": "Pillow",
                "version": "13.0.0",
                "vulns": [
                    {
                        "id": "PYSEC-2026-1",
                        "aliases": ["cve-2026-137940"],
                        "fix_versions": [],
                    }
                ],
            }
        ]
    )
    code = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=alias_payload),
        today=today,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert OK_BANNER in out
    assert "AUDIT EXCEPTION:" in out

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Waiver declared by PYSEC matching CVE alias"
expires_at = "2026-06-30"
package = "foo_bar"
""",
    )
    pep503_payload = _pip_audit_json(
        [
            {
                "name": "foo.bar",
                "version": "1.2.0",
                "vulns": [
                    {
                        "id": "cve-2026-137940",
                        "aliases": ["pysec-2026-1"],
                        "fix_versions": [],
                    }
                ],
            }
        ]
    )
    code_pep = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=pep503_payload),
        today=today,
    )
    out_pep = capsys.readouterr().out
    assert code_pep == 0
    assert OK_BANNER in out_pep

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Waiver using hyphenated PEP 503 package name"
expires_at = "2026-06-30"
package = "foo-bar"
""",
    )
    hyphen_payload = _pip_audit_json(
        [
            {
                "name": "foo_bar",
                "version": "1.2.0",
                "vulns": [{"id": "PYSEC-2026-1", "fix_versions": []}],
            }
        ]
    )
    code_hyphen = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=hyphen_payload),
        today=today,
    )
    assert code_hyphen == 0
    assert OK_BANNER in capsys.readouterr().out

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Only covers pillow package"
expires_at = "2026-06-30"
package = "pillow"
""",
    )
    other_pkg_payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            },
            {
                "name": "other-pkg",
                "version": "2.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            },
        ]
    )
    code_other = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=other_pkg_payload),
        today=today,
    )
    out_other = capsys.readouterr().out
    assert code_other == 1
    assert FAIL_BANNER in out_other
    assert "other-pkg" in out_other
    assert "CVE-2026-137940" in out_other

    second_vuln_payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [
                    {"id": "CVE-2026-137940", "fix_versions": []},
                    {"id": "GHSA-xxxx-yyyy-zzzz", "fix_versions": ["13.0.1"]},
                ],
            }
        ]
    )
    code_second = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=second_vuln_payload),
        today=today,
    )
    out_second = capsys.readouterr().out
    assert code_second == 1
    assert FAIL_BANNER in out_second
    assert "GHSA-xxxx-yyyy-zzzz" in out_second
    assert "pillow" in out_second


def test_audit_fails_when_only_when_unfixed_has_fix_versions_and_overlap_precedence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    write(tmp_path / "uv.lock", "version = 1\n")

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Waiting for pillow upstream fix"
expires_at = "2026-06-30"
package = "pillow"
""",
    )
    fixed_payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": ["13.0.1"]}],
            }
        ]
    )
    code_fixed = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=fixed_payload),
        today=today,
    )
    out_fixed = capsys.readouterr().out
    assert code_fixed == 1
    assert FAIL_BANNER in out_fixed
    assert "CVE-2026-137940" in out_fixed
    assert "pillow" in out_fixed
    assert "13.0.1" in out_fixed
    assert "remove" in out_fixed.lower()
    assert "upgrade" in out_fixed.lower() or "update" in out_fixed.lower()

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Permissive waiver on primary id"
expires_at = "2026-06-30"
only_when_unfixed = false

[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Strict waiver on alias id"
expires_at = "2026-06-30"
only_when_unfixed = true
""",
    )
    overlap_payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [
                    {
                        "id": "PYSEC-2026-1",
                        "aliases": ["CVE-2026-137940"],
                        "fix_versions": ["13.0.1"],
                    }
                ],
            }
        ]
    )
    code_overlap = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=overlap_payload),
        today=today,
    )
    out_overlap = capsys.readouterr().out
    assert code_overlap == 1
    assert FAIL_BANNER in out_overlap
    assert "AUDIT EXCEPTION STALE" not in out_overlap

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Both waivers allow fixed versions"
expires_at = "2026-06-30"
only_when_unfixed = false

[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Alias waiver also allows fixed versions"
expires_at = "2026-06-30"
only_when_unfixed = false
""",
    )
    code_allowed = audit_deps.main(
        [],
        tmp_path,
        runner=JsonFakeRunner(OK, Completed(1, ""), output_text=overlap_payload),
        today=today,
    )
    out_allowed = capsys.readouterr().out
    assert code_allowed == 0
    assert "AUDIT EXCEPTION:" in out_allowed
    assert OK_BANNER in out_allowed


def test_audit_passes_with_ok_banner_when_all_vulns_waived(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "No upstream fix for pillow 13.0.0 yet"
expires_at = "2026-06-30"
package = "pillow"
""",
    )
    payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            }
        ]
    )
    runner = JsonFakeRunner(OK, Completed(1, ""), output_text=payload)

    code = audit_deps.main([], tmp_path, runner=runner, today=date(2026, 6, 1))
    out = capsys.readouterr().out

    assert code == 0
    assert OK_BANNER in out
    assert "AUDIT EXCEPTION:" in out
    assert "AUDIT EXCEPTION STALE" not in out


def test_audit_emits_structured_audit_exception_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Line one\\nFORGED: fake\\t\\tline   two"
expires_at = "2026-06-30"
package = "Pillow"

[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Mitigated in deployment"
expires_at = "2026-07-15"
""",
    )
    payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            },
            {
                "name": "demo-pkg",
                "version": "0.1.0",
                "vulns": [{"id": "PYSEC-2026-1", "fix_versions": []}],
            },
        ]
    )
    runner = JsonFakeRunner(OK, Completed(1, ""), output_text=payload)

    code = audit_deps.main([], tmp_path, runner=runner, today=today)
    lines = capsys.readouterr().out.splitlines()

    assert code == 0
    assert (
        "AUDIT EXCEPTION: id=CVE-2026-137940 package=Pillow expires_at=2026-06-30 "
        "reason=Line one FORGED: fake line two"
    ) in lines
    assert (
        "AUDIT EXCEPTION: id=PYSEC-2026-1 expires_at=2026-07-15 reason=Mitigated in deployment"
    ) in lines
    assert not any(line.startswith("FORGED:") for line in lines)


def test_audit_emits_stale_warning_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    write(tmp_path / "uv.lock", "version = 1\n")
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Advisory withdrawn upstream"
expires_at = "2026-06-30"
""",
    )
    clean_payload = _pip_audit_json(
        [{"name": "pillow", "version": "13.0.0", "vulns": []}],
    )
    runner = JsonFakeRunner(OK, Completed(0, ""), output_text=clean_payload)

    code = audit_deps.main([], tmp_path, runner=runner, today=today)
    out = capsys.readouterr().out

    assert code == 0
    assert "AUDIT EXCEPTION STALE: id=CVE-2026-137940 expires_at=2026-06-30" in out
    assert OK_BANNER in out

    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2026-1"
reason = "Active matched waiver"
expires_at = "2026-06-30"

[[audit.exceptions]]
id = "CVE-2026-137940"
reason = "Advisory withdrawn upstream"
expires_at = "2026-06-30"
""",
    )
    mixed_payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "PYSEC-2026-1", "fix_versions": []}],
            }
        ]
    )
    mixed_runner = JsonFakeRunner(OK, Completed(1, ""), output_text=mixed_payload)
    mixed_code = audit_deps.main([], tmp_path, runner=mixed_runner, today=today)
    mixed_out = capsys.readouterr().out
    assert mixed_code == 0
    assert "AUDIT EXCEPTION: id=PYSEC-2026-1 expires_at=2026-06-30" in mixed_out
    assert "AUDIT EXCEPTION STALE: id=CVE-2026-137940 expires_at=2026-06-30" in mixed_out
    assert OK_BANNER in mixed_out


def test_audit_load_exceptions_and_main_accept_utf8_bom(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = date(2026, 6, 1)
    write(tmp_path / "uv.lock", "version = 1\n")
    toml_body = (
        '[[audit.exceptions]]\nid = "CVE-2026-137940"\n'
        'reason = "BOM-prefixed config waiver"\n'
        'expires_at = "2026-06-30"\n'
    )
    dotdir_cfg = tmp_path / ".harness" / "config.toml"
    dotdir_cfg.parent.mkdir(parents=True, exist_ok=True)
    dotdir_cfg.write_bytes(("\ufeff" + toml_body).encode("utf-8"))

    loaded = audit_deps.load_exceptions(tmp_path)
    assert [exc.id for exc in loaded] == ["CVE-2026-137940"]

    payload = _pip_audit_json(
        [
            {
                "name": "pillow",
                "version": "13.0.0",
                "vulns": [{"id": "CVE-2026-137940", "fix_versions": []}],
            }
        ]
    )
    runner = JsonFakeRunner(OK, Completed(1, ""), output_text=payload)

    code = audit_deps.main([], tmp_path, runner=runner, today=today)
    out = capsys.readouterr().out

    assert code == 0
    assert OK_BANNER in out
    assert "AUDIT EXCEPTION: id=CVE-2026-137940" in out


def test_audit_resolve_config_ignores_directories(tmp_path: Path) -> None:
    write(tmp_path / "uv.lock", "version = 1\n")
    (tmp_path / ".harness" / "config.toml").mkdir(parents=True)
    assert audit_deps.load_exceptions(tmp_path) == ()

    (tmp_path / "harness.toml").mkdir()
    assert audit_deps.load_exceptions(tmp_path) == ()
    assert (
        audit_deps.main(
            [],
            tmp_path,
            runner=FakeRunner(OK, Completed(0, "No known vulnerabilities found")),
            today=date(2026, 6, 1),
        )
        == 0
    )

    (tmp_path / "harness.toml").rmdir()
    _write_waiver_config(
        tmp_path,
        """
[[audit.exceptions]]
id = "PYSEC-2025-42"
reason = "Fallback when dotdir config is a directory"
expires_at = "2026-06-30"
""",
        rel_path="harness.toml",
    )

    loaded = audit_deps.load_exceptions(tmp_path)
    assert [exc.id for exc in loaded] == ["PYSEC-2025-42"]


# check_test_determinism

NON_DETERMINISTIC = """\
import time
import time as t
import datetime as dt
from datetime import date, datetime
from time import sleep as nap

import psutil


def test_clock() -> None:
    datetime.now()
    dt.datetime.utcnow()
    date.today()
    time.time()
    t.time_ns()


def test_sleep() -> None:
    time.sleep(1)
    nap(0.1)
"""

DETERMINISTIC = '''\
"""time.sleep(1) and datetime.now() inside strings never count."""
import time


def test_ok(clock: object) -> None:
    # time.sleep(5) in a comment is not a call
    label = "datetime.now()"
    time.perf_counter()
    time.sleep(0)  # determinism: allow
    assert label
'''


def test_determinism_flags_clock_sleep_and_process_through_aliases() -> None:
    violations = check_test_determinism.check_source(NON_DETERMINISTIC, "tests/test_x.py")

    found = [(v.line, v.rule) for v in violations]
    assert found == [
        (7, "process"),
        (11, "clock"),
        (12, "clock"),
        (13, "clock"),
        (14, "clock"),
        (15, "clock"),
        (19, "sleep"),
        (20, "sleep"),
    ]


def test_determinism_ignores_strings_comments_and_allowed_lines() -> None:
    assert check_test_determinism.check_source(DETERMINISTIC, "tests/test_ok.py") == []


def test_determinism_reports_syntax_errors() -> None:
    violations = check_test_determinism.check_source("def broken(:\n", "tests/test_bad.py")

    assert [v.rule for v in violations] == ["syntax"]


def test_determinism_main_exit_codes_and_custom_hints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "tests" / "test_clean.py", DETERMINISTIC)

    assert check_test_determinism.main([], tmp_path) == 0

    write(tmp_path / "tests" / "unit" / "test_dirty.py", NON_DETERMINISTIC)
    capsys.readouterr()

    code = check_test_determinism.main(
        ["--clock-hint", "use the frozen_clock fixture", "--process-hint", "use ProbeStub"],
        tmp_path,
    )

    out = capsys.readouterr().out
    assert code == 1
    assert "test_dirty.py:11: [clock] datetime.now(): use the frozen_clock fixture" in out
    assert "tests/unit/test_dirty.py:7: [process] import psutil: use ProbeStub" in out
    assert "[sleep] time.sleep()" in out


def test_determinism_paths_and_exclude(tmp_path: Path) -> None:
    write(tmp_path / "tests" / "unit" / "test_clean.py", DETERMINISTIC)
    write(tmp_path / "tests" / "integration" / "test_waits.py", NON_DETERMINISTIC)

    assert check_test_determinism.main(["tests/unit"], tmp_path) == 0
    assert check_test_determinism.main([], tmp_path) == 1
    assert check_test_determinism.main(["--exclude", "tests/integration/*"], tmp_path) == 0


def test_determinism_missing_paths(tmp_path: Path) -> None:
    assert check_test_determinism.main([], tmp_path) == 0
    assert check_test_determinism.main(["tests/missing"], tmp_path) == 2


def test_determinism_ignores_nested_git_worktrees_and_repos(tmp_path: Path) -> None:
    write(tmp_path / "tests" / "test_clean.py", DETERMINISTIC)
    nested_repo = tmp_path / "tests" / "subrepo"
    (nested_repo / ".git").mkdir(parents=True)
    write(nested_repo / "test_bad.py", NON_DETERMINISTIC)
    nested_wt = tmp_path / "tests" / "nested_wt"
    nested_wt.mkdir(parents=True)
    (nested_wt / ".git").write_text("gitdir: ../.git/worktrees/nested_wt\n", encoding="utf-8")
    write(nested_wt / "test_bad2.py", NON_DETERMINISTIC)

    assert check_test_determinism.main([], tmp_path) == 0


def test_determinism_reads_harness_toml_include_and_exempt_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\n'
        'include = ["api/tests/**/*.py"]\n'
        'exempt_paths = ["api/tests/integration_pg/"]\n',
    )
    write(tmp_path / "api" / "tests" / "test_root_clean.py", DETERMINISTIC)
    write(tmp_path / "api" / "tests" / "unit" / "test_clean.py", DETERMINISTIC)
    write(tmp_path / "api" / "tests" / "integration_pg" / "test_db.py", NON_DETERMINISTIC)
    write(tmp_path / "other" / "test_outside.py", NON_DETERMINISTIC)
    write(tmp_path / "api" / "tests" / ".venv" / "test_ignored.py", NON_DETERMINISTIC)
    nested_wt = tmp_path / "api" / "tests" / "subwt"
    nested_wt.mkdir(parents=True)
    (nested_wt / ".git").write_text("gitdir: ../.git/worktrees/subwt\n", encoding="utf-8")
    write(nested_wt / "test_nested.py", NON_DETERMINISTIC)

    assert check_test_determinism.main([], tmp_path) == 0

    write(tmp_path / "api" / "tests" / "unit" / "test_dirty.py", NON_DETERMINISTIC)
    capsys.readouterr()
    code = check_test_determinism.main([], tmp_path)
    out = capsys.readouterr().out
    assert code == 1
    assert "api/tests/unit/test_dirty.py" in out
    assert "integration_pg" not in out
    assert "other/test_outside.py" not in out

    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\ninclude = ["missing/**/*.py"]\n',
    )
    capsys.readouterr()
    assert check_test_determinism.main([], tmp_path) == 0
    assert (
        "TEST DETERMINISM PASSED: 0 file(s) matched [determinism] include."
        in capsys.readouterr().out
    )


def test_determinism_explicit_paths_skip_include_but_keep_exemptions(tmp_path: Path) -> None:
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\n'
        'include = ["api/tests/**/*.py"]\n'
        'exempt_paths = ["api/tests/integration_pg/"]\n',
    )
    write(tmp_path / "other" / "test_outside.py", NON_DETERMINISTIC)
    write(tmp_path / "api" / "tests" / "integration_pg" / "test_db.py", NON_DETERMINISTIC)

    assert check_test_determinism.main(["other/test_outside.py"], tmp_path) == 1
    assert check_test_determinism.main(["api/tests/integration_pg"], tmp_path) == 0
    assert (
        check_test_determinism.main(["other/test_outside.py", "--exclude", "other/*"], tmp_path)
        == 0
    )


def test_determinism_empty_include_falls_back_to_tests_with_exempt_paths(tmp_path: Path) -> None:
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\n'
        "include = []\n"
        'exempt_paths = ["tests/integration_pg/"]\n',
    )
    write(tmp_path / "tests" / "test_clean.py", DETERMINISTIC)
    write(tmp_path / "tests" / "integration_pg" / "test_db.py", NON_DETERMINISTIC)

    assert check_test_determinism.main([], tmp_path) == 0

    write(tmp_path / "tests" / "test_dirty.py", NON_DETERMINISTIC)
    assert check_test_determinism.main([], tmp_path) == 1


def test_static_include_roots_limit_walk_and_wildcard_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\ninclude = ["tests/unit/**"]\n',
    )
    write(tmp_path / "tests" / "unit" / "test_clean.py", DETERMINISTIC)
    write(tmp_path / "tests" / "unit" / "sub" / "test_dirty.py", NON_DETERMINISTIC)
    write(tmp_path / "src" / "app.py", NON_DETERMINISTIC)
    write(tmp_path / "docs" / "extra" / "helper.py", NON_DETERMINISTIC)

    walked_roots: list[Path] = []
    real_walk = os.walk

    def spy_walk(top: Path | str, *args: object, **kwargs: object) -> object:
        walked_roots.append(Path(top).resolve())
        return real_walk(top, *args, **kwargs)  # type: ignore[arg-type]  # Req 3.5: forward os.walk in spy

    monkeypatch.setattr(check_test_determinism.os, "walk", spy_walk)

    assert check_test_determinism.main([], tmp_path) == 1
    assert walked_roots == [(tmp_path / "tests" / "unit").resolve()]
    capsys.readouterr()

    # Wildcard at pattern start falls back safely to walking repo root.
    walked_roots.clear()
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\ninclude = ["**/test_*.py"]\n',
    )
    assert check_test_determinism.main([], tmp_path) == 1
    assert tmp_path.resolve() in walked_roots
    capsys.readouterr()

    # Overlapping prefixes deduplicate roots and avoid duplicate findings.
    walked_roots.clear()
    write(
        tmp_path / "harness.toml",
        '[project]\nname = "demo"\n\n[determinism]\ninclude = ["tests/**", "tests/unit/**"]\n',
    )
    assert check_test_determinism.main([], tmp_path) == 1
    out = capsys.readouterr().out
    assert walked_roots == [(tmp_path / "tests").resolve()]
    assert out.count("tests/unit/sub/test_dirty.py:7:") == 1


def test_excluded_dirs_prune_caches(tmp_path: Path) -> None:
    assert {".pytest_cache", ".ruff_cache", ".mypy_cache"} <= check_test_determinism.EXCLUDED_DIRS

    clean = write(tmp_path / "tests" / "test_clean.py", DETERMINISTIC)
    write(tmp_path / "tests" / ".pytest_cache" / "v" / "test_bad.py", NON_DETERMINISTIC)
    write(tmp_path / "tests" / ".ruff_cache" / "0.1" / "test_bad.py", NON_DETERMINISTIC)
    write(tmp_path / "tests" / ".mypy_cache" / "3.11" / "test_bad.py", NON_DETERMINISTIC)

    assert check_test_determinism.iter_python_files(tmp_path / "tests") == [clean]


@pytest.mark.parametrize(
    "raw_config",
    [
        "[determinism]\ninclude = [\n",
        'determinism = "x"\n',
        '[determinism]\nunknown = ["x"]\n',
        '[determinism]\ninclude = "api/tests/**/*.py"\n',
        '[determinism]\ninclude = [""]\n',
    ],
)
def test_determinism_invalid_config_exits_2(
    tmp_path: Path, raw_config: str, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "harness.toml", raw_config)

    assert check_test_determinism.main([], tmp_path) == 2
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_python_pack_determinism_gate_matches_nested_tests() -> None:
    pack = config.load_pack(config.REPO_ROOT, "python")
    gate = next(g for g in pack.gates if g.name == "py-determinism")

    assert gate.requires_glob == "**/test_*.py"
    assert gate.fast is True


def test_python_pack_ruff_excludes_dotdir() -> None:
    pack = config.load_pack(config.REPO_ROOT, "python")
    for gate_name in ("py-format", "py-lint"):
        gate = next(g for g in pack.gates if g.name == gate_name)
        assert "--exclude" in gate.command
        idx = gate.command.index("--exclude")
        assert gate.command[idx + 1] == ".harness"


def test_audit_deps_find_root_supports_dotdir_and_legacy(tmp_path: Path) -> None:
    dotdir_repo = tmp_path / "dotdir"
    write(dotdir_repo / ".harness" / "config.toml", '[project]\nname = "demo"\n')
    dotdir_sub = dotdir_repo / "src" / "pkg"
    dotdir_sub.mkdir(parents=True)

    legacy_repo = tmp_path / "legacy"
    write(legacy_repo / "harness.toml", '[project]\nname = "legacy"\n')
    legacy_sub = legacy_repo / "src"
    legacy_sub.mkdir(parents=True)

    assert audit_deps.find_root(dotdir_sub) == dotdir_repo.resolve()
    assert audit_deps.find_root(legacy_sub) == legacy_repo.resolve()


def test_determinism_resolves_dotdir_config_and_legacy_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dotdir_repo = tmp_path / "dotdir"
    write(
        dotdir_repo / ".harness" / "config.toml",
        '[project]\nname = "demo"\n\n[determinism]\n'
        'include = ["api/tests/**/*.py"]\n'
        'exempt_paths = ["api/tests/exempt/"]\n',
    )
    write(dotdir_repo / "api" / "tests" / "test_clean.py", DETERMINISTIC)
    write(dotdir_repo / "api" / "tests" / "exempt" / "test_skip.py", NON_DETERMINISTIC)
    write(dotdir_repo / "other" / "test_outside.py", NON_DETERMINISTIC)

    assert check_test_determinism.find_root(dotdir_repo / "api" / "tests") == dotdir_repo.resolve()
    assert check_test_determinism.main([], dotdir_repo) == 0
    capsys.readouterr()

    write(dotdir_repo / "api" / "tests" / "test_dirty.py", NON_DETERMINISTIC)
    assert check_test_determinism.main([], dotdir_repo) == 1
    assert "api/tests/test_dirty.py" in capsys.readouterr().out

    # Precedence: .harness/config.toml overrides legacy harness.toml when both exist.
    write(
        dotdir_repo / "harness.toml",
        '[project]\nname = "legacy"\n\n[determinism]\ninclude = ["other/**/*.py"]\n',
    )
    assert check_test_determinism.main([], dotdir_repo) == 1
    out = capsys.readouterr().out
    assert "api/tests/test_dirty.py" in out
    assert "other/test_outside.py" not in out


def test_comments_resolves_dotdir_config_and_legacy_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dotdir_repo = tmp_path / "dotdir"
    write(
        dotdir_repo / ".harness" / "config.toml",
        '[project]\nname = "demo"\n\n[comments]\ninclude = ["src/**"]\n'
        'exempt_paths = ["src/legacy/"]\n',
    )
    write(dotdir_repo / "src" / "clean.py", CLEAN)
    write(dotdir_repo / "src" / "legacy" / "old.py", DIRTY)
    write(dotdir_repo / "other" / "outside.py", DIRTY)

    assert verificar_comentarios.find_root(dotdir_repo / "src") == dotdir_repo.resolve()
    assert verificar_comentarios.main([], dotdir_repo) == 0
    assert "1 file(s) checked" in capsys.readouterr().out

    write(dotdir_repo / "src" / "dirty.py", DIRTY)
    assert verificar_comentarios.main([], dotdir_repo) == 1
    assert "src/dirty.py:" in capsys.readouterr().out

    write(dotdir_repo / ".harness" / "config.toml", "[comments]\ninclude = [\n")
    assert verificar_comentarios.main([], dotdir_repo) == 2
    err_out = capsys.readouterr().out
    assert "HARNESS CONFIG INVALID" in err_out
    assert ".harness/config.toml" in err_out


# verificar_comentarios

DIRTY = '''\
"""Module docstring.

Notes
-----
Rewritten on 2024-03-01 after the incident.
"""

VALUE = "2024-03-01"  # comment with 31/12/2024 inside


def run() -> None:
    # ===========
    # FIX: handle empty input
    # see cell 3 for the source table
    # kept since v2 for callers
    return None
'''

CLEAN = '''\
"""Loads the configuration and validates every gate.

The API pins api-version 2024-06-01 on purpose.
Dates use the format: 2024-01-31.
"""

LIMIT = "2024-03-01"  # a literal in code is data, not a comment


def run() -> None:
    # New items start open because the reviewer closes them.
    # fixed width columns keep the report aligned
    # 2024-03-01 stays here for an audited reason  comments: allow
    return None
'''


def comment_rules(text: str, path: str = "src/a.py") -> list[tuple[int, str]]:
    units = verificar_comentarios.units_for(text, path)
    return [(v.unit.line, v.rule) for v in verificar_comentarios.violations_in(units, path)]


def test_comments_flags_dates_banners_labels_cells_and_versions() -> None:
    assert comment_rules(DIRTY) == [
        (5, "DATE"),
        (8, "DATE"),
        (12, "BANNER"),
        (13, "LABEL"),
        (14, "CELL"),
        (15, "VERSION"),
    ]


def test_comments_accepts_present_tense_examples_and_allow_marker() -> None:
    assert comment_rules(CLEAN) == []


def test_comments_reads_notebook_markdown_and_code_cells() -> None:
    notebook = {
        "cells": [
            {"cell_type": "markdown", "source": ["# Report\n", "Updated 2024-05-02\n"]},
            {"cell_type": "code", "source": "%pip list\n# NEW: faster join\nx = 1\n"},
        ]
    }

    path = "notebooks/report.ipynb"
    units = verificar_comentarios.units_for(json.dumps(notebook), path)
    found = verificar_comentarios.violations_in(units, path)

    assert [(v.location(), v.rule) for v in found] == [
        ("notebooks/report.ipynb:cell 0:line 2", "DATE"),
        ("notebooks/report.ipynb:cell 1:line 2", "LABEL"),
    ]


DATABRICKS_HEADER = "# Databricks notebook source"
DATABRICKS_SEPARATOR = "# COMMAND ----------"


def databricks(*lines: str) -> str:
    return "\n".join((DATABRICKS_HEADER, *lines)) + "\n"


def test_comments_databricks_source_header_and_separators_pass() -> None:
    text = databricks(
        "x = 1", "", DATABRICKS_SEPARATOR, "", "# MAGIC %md", "# MAGIC -----", "y = 2"
    )

    assert comment_rules(text) == []


def test_comments_databricks_magic_lines_are_checked_as_markdown() -> None:
    text = databricks("# MAGIC ## Carga de 2024-03-01", "# MAGIC -----")

    assert comment_rules(text) == [(2, "DATE")]


def test_comments_separator_without_databricks_header_is_a_banner() -> None:
    text = "x = 1\n" + DATABRICKS_SEPARATOR + "\ny = 2\n"

    assert comment_rules(text) == [(2, "BANNER")]


def test_comments_databricks_source_still_flags_other_comments() -> None:
    text = databricks("# ======", "# 2024-03-01 reload", "# FIX: retry", "x = 1")

    assert comment_rules(text) == [(2, "BANNER"), (3, "DATE"), (4, "LABEL")]


def make_repo(root: Path) -> None:
    write(
        root / "harness.toml",
        '[project]\nname = "demo"\n\n[comments]\ninclude = ["src/**"]\n'
        'exempt_paths = ["src/legacy/"]\n',
    )
    write(root / "src" / "clean.py", CLEAN)
    write(root / "src" / "legacy" / "old.py", DIRTY)
    write(root / "other" / "outside.py", DIRTY)


def test_comments_main_is_clean_within_configured_scope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path)

    assert verificar_comentarios.main([], tmp_path) == 0
    assert "1 file(s) checked" in capsys.readouterr().out


def test_comments_main_fails_with_exit_1_and_repair_hints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path)
    write(tmp_path / "src" / "dirty.py", DIRTY)

    code = verificar_comentarios.main([], tmp_path)

    out = capsys.readouterr().out
    assert code == 1
    assert "src/dirty.py:13: [LABEL] # FIX: handle empty input" in out
    assert "src/legacy/old.py" not in out
    assert "other/outside.py" not in out
    assert "- BANNER: " in out
    assert verificar_comentarios.FOOTER in out


def test_comments_explicit_paths_skip_include_but_keep_exemptions(tmp_path: Path) -> None:
    make_repo(tmp_path)

    assert verificar_comentarios.main(["other/outside.py"], tmp_path) == 1
    assert verificar_comentarios.main(["src/legacy"], tmp_path) == 0
    assert verificar_comentarios.main(["src/missing.py"], tmp_path) == 2


def test_comments_without_config_scans_whole_repository(tmp_path: Path) -> None:
    write(tmp_path / "pkg" / "mod.py", DIRTY)
    write(tmp_path / ".venv" / "lib" / "dep.py", DIRTY)

    assert verificar_comentarios.main(["pkg"], tmp_path) == 1
    assert verificar_comentarios.main([], tmp_path) == 1
    (tmp_path / "pkg" / "mod.py").write_text(CLEAN, encoding="utf-8")
    assert verificar_comentarios.main([], tmp_path) == 0


@pytest.mark.parametrize(
    "config",
    [
        "[comments]\ninclude = [\n",
        '[comments]\ninclude = "src/**"\n',
        '[comments]\nunknown = ["x"]\n',
    ],
)
def test_comments_invalid_config_exits_2(
    tmp_path: Path, config: str, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "harness.toml", config)

    assert verificar_comentarios.main([], tmp_path) == 2
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out


def test_comments_unreadable_notebook_exits_2(tmp_path: Path) -> None:
    write(tmp_path / "nb.ipynb", "not json")

    assert verificar_comentarios.main([], tmp_path) == 2


# check_alembic_migrations


def test_alembic_gate_registered_and_static_ast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = config.load_pack(config.REPO_ROOT, "python")
    gate = next(g for g in pack.gates if g.name == "py-alembic")

    assert gate.group == "stack"
    assert gate.fast is True
    assert gate.requires_glob == "**/migrations/versions/*.py"
    assert gate.command == ("python", "harness/packs/python/scripts/check_alembic_migrations.py")

    write(
        tmp_path / "migrations" / "versions" / "001_init.py",
        'revision = "001_init"\ndown_revision = None\nraise RuntimeError("boom")\n',
    )
    monkeypatch.chdir(tmp_path)

    assert check_alembic_migrations.main([]) == 0


def test_alembic_rejects_revision_over_32_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    long_rev = "a" * 33
    write(
        tmp_path / "migrations" / "versions" / "001_long.py",
        f'# migration\nrevision = "{long_rev}"\ndown_revision = None\n',
    )
    monkeypatch.chdir(tmp_path)

    code = check_alembic_migrations.main([])
    out = capsys.readouterr().out

    assert code == 1
    assert "migrations/versions/001_long.py:2" in out
    assert long_rev in out
    assert "VARCHAR(32)" in out


@pytest.mark.parametrize(
    ("files", "expected_code", "expected_substrings"),
    [
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = None\n',
                "migrations/versions/002.py": 'revision = "r2"\ndown_revision = "r1"\n',
            },
            0,
            (),
            id="linear_valid",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = None\n',
                "migrations/versions/002a.py": 'revision = "r2a"\ndown_revision = "r1"\n',
                "migrations/versions/002b.py": 'revision = "r2b"\ndown_revision = "r1"\n',
                "migrations/versions/003.py": 'revision = "r3"\ndown_revision = ("r2a", "r2b")\n',
            },
            0,
            (),
            id="merge_revision_valid",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = None\n',
                "migrations/versions/002a.py": 'revision = "r2a"\ndown_revision = "r1"\n',
                "migrations/versions/002b.py": 'revision = "r2b"\ndown_revision = "r1"\n',
            },
            1,
            ("head", "r2a", "r2b"),
            id="two_concurrent_heads",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = None\n',
                "migrations/versions/002.py": 'revision = "r1"\ndown_revision = None\n',
            },
            1,
            ("migrations/versions/001.py:1", "migrations/versions/002.py:1", "r1"),
            id="duplicate_revision",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = "missing_rev"\n',
            },
            1,
            ("migrations/versions/001.py:2", "missing_rev"),
            id="missing_down_revision",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "r1"\ndown_revision = "r2"\n',
                "migrations/versions/002.py": 'revision = "r2"\ndown_revision = "r1"\n',
            },
            1,
            ("0 heads", "cycle"),
            id="cycle_zero_heads",
        ),
        pytest.param(
            {
                "migrations/versions/001.py": 'revision = "a"\ndown_revision = None\n',
                "migrations/versions/002.py": 'revision = "b"\ndown_revision = "a"\n',
                "migrations/versions/003.py": 'revision = "c"\ndown_revision = "d"\n',
                "migrations/versions/004.py": 'revision = "d"\ndown_revision = "c"\n',
            },
            1,
            ("c", "d", "unreachable"),
            id="disconnected_cycle_with_valid_chain",
        ),
    ],
)
def test_alembic_graph_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    expected_code: int,
    expected_substrings: tuple[str, ...],
) -> None:
    for rel, content in files.items():
        write(tmp_path / rel, content)
    monkeypatch.chdir(tmp_path)

    code = check_alembic_migrations.main([])
    out = capsys.readouterr().out

    assert code == expected_code
    for expected in expected_substrings:
        assert expected in out


def test_alembic_skips_when_no_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path / "src" / "app.py", "x = 1\n")
    monkeypatch.chdir(tmp_path)

    assert check_alembic_migrations.main([]) == 0

    pack = config.load_pack(config.REPO_ROOT, "python")
    gate = next(g for g in pack.gates if g.name == "py-alembic")
    ran: list[str] = []

    def fake_runner(cmd: Sequence[str], _timeout: int) -> verify.RunResult:
        ran.append(" ".join(cmd))
        return verify.RunResult(0, "")

    ok, report = verify.run_gates((gate,), fake_runner, root=tmp_path)

    assert ok
    assert ran == []
    assert "SKIPPED: py-alembic" in report


def test_alembic_ignores_init_prunes_dirs_and_supports_annassign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "migrations" / "versions" / "__init__.py", "# package marker\n")
    write(tmp_path / ".venv" / "migrations" / "versions" / "bad.py", "revision = 'x' * 40\n")
    write(
        tmp_path / "services" / "api" / "migrations" / "versions" / "001.py",
        'revision: str = "r1"\ndown_revision: str | None = None\n',
    )
    write(
        tmp_path / "services" / "api" / "migrations" / "versions" / "002.py",
        'revision: str = "r2"\ndown_revision: list[str] = ["r1"]\n',
    )
    monkeypatch.chdir(tmp_path)

    assert check_alembic_migrations.main([]) == 0


def test_alembic_syntax_error_and_missing_path_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "migrations" / "versions" / "001.py", "def broken(:\n")
    monkeypatch.chdir(tmp_path)

    code = check_alembic_migrations.main([])
    out = capsys.readouterr().out

    assert code == 2
    assert "SyntaxError" in out
    assert check_alembic_migrations.main(["does/not/exist"]) == 2


def test_alembic_recursion_error_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        tmp_path / "migrations" / "versions" / "001.py",
        'revision = "r1"\ndown_revision = None\n',
    )
    monkeypatch.chdir(tmp_path)
    real_parse = check_alembic_migrations.ast.parse

    def _boom(
        source: str | bytes, filename: str | bytes = "<unknown>", mode: str = "exec"
    ) -> object:
        if isinstance(filename, str) and filename.endswith("001.py"):
            raise RecursionError("maximum recursion depth exceeded")
        return real_parse(source, filename=filename, mode=mode)

    monkeypatch.setattr(check_alembic_migrations.ast, "parse", _boom)

    code = check_alembic_migrations.main([])
    out = capsys.readouterr().out

    assert code == 2
    assert "RecursionError" in out


def test_alembic_explicit_paths_and_missing_revision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path / "migrations" / "versions" / "001.py", "down_revision = None\n")

    code = check_alembic_migrations.main([str(tmp_path / "migrations" / "versions")])
    out = capsys.readouterr().out

    assert code == 1
    assert "001.py:1" in out
