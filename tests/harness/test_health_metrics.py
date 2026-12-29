"""Deterministic unit tests for health_metrics.py core (Task 3)."""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import cast

import config
import doctor
import health_metrics
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 28)
FIXED_NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
SENTINEL = "SENTINEL_FREE_TEXT_DO_NOT_LEAK_9911"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _make_exception(
    exc_id: str,
    expires_at: date,
    *,
    package: str = "pillow",
    reason: str = "HOSTILE_WAIVER_REASON_DO_NOT_EMIT",
    only_when_unfixed: bool = True,
    adr: str = "docs/adr/0072-audit-exceptions.md",
) -> config.AuditException:
    return config.AuditException(
        id=exc_id,
        reason=reason,
        expires_at=expires_at,
        package=package,
        only_when_unfixed=only_when_unfixed,
        adr=adr,
    )


def test_load_project_config_precedence_dotdir_over_legacy(tmp_path: Path) -> None:
    """Req 1.5: .harness/config.toml takes precedence over harness.toml without core.toml."""
    _write(
        tmp_path / "harness.toml",
        """
[project]
name = "legacy-app"

[gardening]
window_days = 14
""",
    )
    _write(
        tmp_path / ".harness" / "config.toml",
        """
[project]
name = "dotdir-app"

[gardening]
window_days = 45
top_hotspots = 7

[[audit.exceptions]]
id = "CVE-2026-10001"
package = "requests"
reason = "Waiting for upstream patch release"
expires_at = "2027-01-10"
only_when_unfixed = true
adr = "docs/adr/0072-waiver.md"
""",
    )

    loaded, label = health_metrics.load_project_config(tmp_path)

    assert loaded is not None
    assert label == ".harness/config.toml"
    assert loaded.project_name == "dotdir-app"
    assert loaded.gardening.window_days == 45
    assert loaded.gardening.top_hotspots == 7
    assert len(loaded.audit.exceptions) == 1
    assert loaded.audit.exceptions[0].id == "CVE-2026-10001"


def test_load_project_config_legacy_fallback_without_core(tmp_path: Path) -> None:
    """Req 1.5: harness.toml is loaded when .harness/config.toml is absent (no core.toml needed)."""
    _write(
        tmp_path / "harness.toml",
        """
[project]
name = "legacy-only"

[gardening]
zero_audit_days = 5
""",
    )

    loaded, label = health_metrics.load_project_config(tmp_path)

    assert loaded is not None
    assert label == "harness.toml"
    assert loaded.project_name == "legacy-only"
    assert loaded.gardening.zero_audit_days == 5


def test_load_project_config_zero_config_when_absent(tmp_path: Path) -> None:
    """Req 1.6: missing config files with no --config returns (None, '')."""
    loaded, label = health_metrics.load_project_config(tmp_path)

    assert loaded is None
    assert label == ""


def test_load_project_config_explicit_missing_raises(tmp_path: Path) -> None:
    """Req 1.6 / 2.6: missing explicit --config raises HealthMetricsError."""
    with pytest.raises(health_metrics.HealthMetricsError, match="config"):
        health_metrics.load_project_config(tmp_path, config_path=tmp_path / "missing.toml")


def test_load_project_config_invalid_toml_raises(tmp_path: Path) -> None:
    """Req 1.5 / 2.6: malformed TOML raises HealthMetricsError."""
    bad = _write(tmp_path / "harness.toml", "[gardening\nwindow_days = 'nope'")

    with pytest.raises(health_metrics.HealthMetricsError, match="config"):
        health_metrics.load_project_config(tmp_path, config_path=bad)


def test_load_project_config_invalid_schema_raises(tmp_path: Path) -> None:
    """Req 1.5 / 2.6: schema violation in [gardening] raises HealthMetricsError."""
    bad = _write(
        tmp_path / "harness.toml",
        """
[gardening]
window_days = 999
""",
    )

    with pytest.raises(health_metrics.HealthMetricsError, match="window_days"):
        health_metrics.load_project_config(tmp_path, config_path=bad)


def test_health_metrics_not_in_core_required_gates() -> None:
    """Req 1.7: core.toml must stay 100% opt-in without health-metrics."""
    raw = tomllib.loads((REPO_ROOT / "harness" / "core.toml").read_text(encoding="utf-8"))
    required_gates = raw["controls"]["required_gates"]
    gate_names = [gate["name"] for gate in raw["gates"]]

    assert "health-metrics" not in required_gates
    assert "health-metrics" not in gate_names


def test_collect_waivers_empty() -> None:
    """Req 4.1: empty waivers report zero counts and min_days_to_expiry=None."""
    result = health_metrics.collect_waivers((), TODAY)

    assert result == {
        "total": 0,
        "expired": 0,
        "expiring_within_14d": 0,
        "min_days_to_expiry": None,
        "items": [],
    }


def test_collect_waivers_inclusive_boundaries_ordering_and_no_free_text() -> None:
    """Req 3.4 / 4.1: inclusive expiry, ordering (days_remaining, id), no reason/adr emitted."""
    exceptions = (
        _make_exception("CVE-2026-0015", date(2027, 1, 12)),  # +15d
        _make_exception("CVE-2026-0014", date(2027, 1, 11)),  # +14d
        _make_exception("CVE-2026-0002", date(2026, 12, 28), only_when_unfixed=False),  # 0d
        _make_exception("CVE-2026-0001", date(2026, 12, 28)),  # 0d (sorts before 0002)
        _make_exception(
            "CVE-2026-0000",
            date(2026, 12, 27),  # -1d (expired)
            reason="HOSTILE_OVERRIDE_MARKER_DO_NOT_EMIT",
            adr="docs/adr/0072-secret-hostile.md",
        ),
    )

    result = health_metrics.collect_waivers(exceptions, TODAY)

    assert result["total"] == 5
    assert result["expired"] == 1
    assert result["expiring_within_14d"] == 3  # 0, 0, 14 (not -1, not 15)
    assert result["min_days_to_expiry"] == -1

    raw_items = result["items"]
    assert isinstance(raw_items, list)
    items = cast(list[dict[str, object]], raw_items)
    assert [item["id"] for item in items] == [
        "CVE-2026-0000",
        "CVE-2026-0001",
        "CVE-2026-0002",
        "CVE-2026-0014",
        "CVE-2026-0015",
    ]
    expected_keys = {"id", "package", "expires_at", "days_remaining", "only_when_unfixed"}
    for item in items:
        assert set(item.keys()) == expected_keys
        assert "reason" not in item
        assert "adr" not in item
    serialized = repr(result)
    assert "HOSTILE_OVERRIDE_MARKER_DO_NOT_EMIT" not in serialized
    assert "HOSTILE_WAIVER_REASON_DO_NOT_EMIT" not in serialized
    assert "0072-secret-hostile" not in serialized


def test_python_suppressions_comments_and_ast_aliases_ignore_strings() -> None:
    """Req 4.2: count real comments and pytest decorators, ignore strings/f-strings/docstrings."""
    # Construct directive strings dynamically so test_integrity ignores them as non-comment data.
    source = (
        '"""Docstring with # no' + "qa and # type: ign" + "ore and @pytest.mark.sk" + 'ip."""\n'
        "import pytest as pt\n"
        "from pytest import mark\n"
        "from pytest.mark import skip as s\n"
        'TEXT = "# no' + "qa: E501 # type: ign" + 'ore[misc]"\n'
        'FSTR = f"{TEXT} # no' + 'qa"\n'
        "DEC = '@pytest.mark.xf" + "ail'\n"
        "x = 1  # no" + "qa\n"
        "y = 2  # no" + "qa: E501\n"
        "z = 3  # type: ign" + "ore\n"
        "w = 4  # type: ign" + "ore[misc]\n"
        "@pt.mark.skip(reason='waiting')\n"
        "def test_a() -> None:\n"
        "    pass\n"
        "@mark.skipif(True, reason='platform')\n"
        "async def test_b() -> None:\n"
        "    pass\n"
        "@s\n"
        "class TestC:\n"
        "    @pt.mark.xfail(reason='known bug')\n"
        "    def test_inner(self) -> None:\n"
        "        pass\n"
    )

    counts = health_metrics.count_python_suppressions(source, "tests/test_sample.py")

    assert counts.py_noqa == 2
    assert counts.py_type_ignore == 2
    assert counts.py_pytest_skip_xfail == 4
    assert counts.js_eslint_disable == 0
    assert counts.ts_expect_error == 0
    assert counts.ts_ignore == 0
    assert counts.total == 8


def test_python_suppressions_syntax_error_degrades_safely() -> None:
    """Req 4.2: SyntaxError yields 0 decorators without raising."""
    source = "def broken(:\n    x = 1  # no" + "qa: E501\n"

    counts = health_metrics.count_python_suppressions(source, "src/broken.py")

    assert counts.py_noqa == 1
    assert counts.py_pytest_skip_xfail == 0
    assert counts.total == 1


def test_js_ts_suppressions_lexer_ignores_strings_and_nested_templates() -> None:
    """Req 4.3: count JS/TS comment directives while ignoring strings and template literals."""
    source = "\n".join(
        [
            'const s1 = "// eslint-disable @ts-ignore";',
            "const s2 = '/* eslint-disable-next-line @ts-expect-error */';",
            r'const s3 = "escaped quote \" // @ts-ignore still string";',
            r"const s4 = 'escaped quote \' /* eslint-disable */ still string';",
            r'const s5 = "escaped backslash \\"; // @ts-ignore',
            "const t1 = `template // eslint-disable /* @ts-expect-error */`;",
            "const t2 = `outer ${`inner // @ts-ignore`} // eslint-disable-line`;",
            "const t3 = `expr ${(() => { // @ts-expect-error",
            "  return { a: 1 };",
            "})()} tail // eslint-disable`;",
            "// eslint-disable-next-line no-console",
            "/* eslint-disable no-alert */",
            "/* eslint-disable-line semi */",
            "// @ts-expect-error legacy typing",
            "/* @ts-ignore */",
            "console.log(s1, s2, s3, s4, s5, t1, t2, t3);",
        ]
    )

    counts = health_metrics.count_js_ts_suppressions(source)

    assert counts.js_eslint_disable == 3
    assert counts.ts_expect_error == 2
    assert counts.ts_ignore == 2
    assert counts.py_noqa == 0
    assert counts.py_type_ignore == 0
    assert counts.py_pytest_skip_xfail == 0
    assert counts.total == 7


def test_collect_suppressions_separates_prod_and_test_and_skips_vendor(tmp_path: Path) -> None:
    """Req 4.4: raw counts, prod vs test split, and vendor/symlink skipping."""
    _write(
        tmp_path / "src" / "app.py",
        "a = 1  # no" + "qa\nb = 2  # type: ign" + "ore[arg-type]\n",
    )
    _write(tmp_path / "src" / "ui.ts", "// eslint-disable-next-line no-any\n// @ts-expect-error\n")
    _write(tmp_path / "src" / "clean.py", "def ok() -> int:\n    return 1\n")
    _write(
        tmp_path / "tests" / "test_app.py",
        "import pytest\n@pytest.mark.skip(reason='slow')\ndef test_x() -> None:\n    pass\n",
    )
    _write(tmp_path / "src" / "widget.test.ts", "// @ts-ignore\n")
    # Excluded directories must not be counted.
    for ignored in (
        ".git",
        ".venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".harness",
        ".agents",
        ".claude",
    ):
        _write(tmp_path / ignored / "ignored.py", "x = 1  # no" + "qa\n")
        _write(tmp_path / ignored / "ignored.ts", "// @ts-ignore\n")

    # Symlink escaping repo must be ignored.
    outside = tmp_path.parent / f"{tmp_path.name}_outside.py"
    outside.write_text("leak = 1  # no" + "qa\n", encoding="utf-8")
    link = tmp_path / "src" / "escape.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pass
    else:
        assert link.is_symlink()

    try:
        summary = health_metrics.collect_suppressions(tmp_path, config.GardeningSettings())
    finally:
        if outside.exists():
            outside.unlink()

    by_kind = summary.counts.by_kind()
    assert set(by_kind.keys()) == {
        "py_noqa",
        "py_type_ignore",
        "py_pytest_skip_xfail",
        "js_eslint_disable",
        "ts_expect_error",
        "ts_ignore",
    }
    assert summary.counts.total == sum(by_kind.values()) == 6
    assert summary.counts.py_noqa == 1
    assert summary.counts.py_type_ignore == 1
    assert summary.counts.py_pytest_skip_xfail == 1
    assert summary.counts.js_eslint_disable == 1
    assert summary.counts.ts_expect_error == 1
    assert summary.counts.ts_ignore == 1
    assert summary.prod_files_with_suppressions == 2
    assert summary.test_files_with_suppressions == 2
    assert summary.per_file_counts == {
        "src/app.py": 2,
        "src/ui.ts": 2,
        "src/widget.test.ts": 1,
        "tests/test_app.py": 1,
    }


def test_boundary_exceptions_absent(tmp_path: Path) -> None:
    """Req 4.5: no config and no reports yields configured=False, total=0, by_rule={}."""
    result = health_metrics.collect_boundary_exceptions(tmp_path)

    assert result.configured is False
    assert result.total == 0
    assert result.by_rule == {}


def test_boundary_exceptions_importlinter_ini(tmp_path: Path) -> None:
    """Req 4.5: passive .importlinter reading counts ignore_imports entries."""
    _write(
        tmp_path / ".importlinter",
        """
[importlinter]
root_package = myapp

[importlinter:contract:core-no-infra]
name = Core must not import infra
type = forbidden
source_modules =
    myapp.core
forbidden_modules =
    myapp.infra
ignore_imports =
    myapp.core.legacy -> myapp.infra.db
    # commented entry should not count
    myapp.core.cli -> myapp.infra.http

[importlinter:contract:empty-exceptions]
name = No exceptions
ignore_imports =
""",
    )

    result = health_metrics.collect_boundary_exceptions(tmp_path)

    assert result.configured is True
    assert result.total == 2
    assert result.by_rule == {"importlinter:core-no-infra": 2}


def test_boundary_exceptions_pyproject_and_sensor_reports(tmp_path: Path) -> None:
    """Req 4.5: combines pyproject.toml [tool.importlinter] and SensorReport.exceptions."""
    _write(
        tmp_path / "pyproject.toml",
        """
[tool.importlinter]
root_package = "myapp"

[[tool.importlinter.contracts]]
id = "domain-pure"
name = "Domain purity"
ignore_imports = [
    "myapp.domain.a -> myapp.web.b",
    "",
]

[[tool.importlinter.contracts]]
name = "API Layers"
ignore_imports = [
    "myapp.api.x -> myapp.db.y",
    "myapp.api.z -> myapp.db.w",
]
""",
    )
    reports = (
        health_metrics.SensorReport(source="dep-cruiser", by_rule={"no-cycles": 2}, exceptions=3),
        health_metrics.SensorReport(source="ruff-ci", by_rule={"E501": 1}, exceptions=0),
    )

    result = health_metrics.collect_boundary_exceptions(tmp_path, reports)

    assert result.configured is True
    assert result.total == 6
    assert result.by_rule == {
        "importlinter:api-layers": 2,
        "importlinter:domain-pure": 1,
        "report:dep-cruiser": 3,
    }


def test_boundary_exceptions_report_only_with_exceptions_sets_configured(tmp_path: Path) -> None:
    """Req 4.5: report with exceptions > 0 sets configured=True even without passive config."""
    reports = (health_metrics.SensorReport(source="tach", by_rule={}, exceptions=2),)

    result = health_metrics.collect_boundary_exceptions(tmp_path, reports)

    assert result.configured is True
    assert result.total == 2
    assert result.by_rule == {"report:tach": 2}


def test_boundary_exceptions_report_zero_exceptions_stays_unconfigured(tmp_path: Path) -> None:
    """Req 4.5: report with exceptions == 0 and no passive config keeps configured=False."""
    reports = (health_metrics.SensorReport(source="ruff-ci", by_rule={"E501": 4}, exceptions=0),)

    result = health_metrics.collect_boundary_exceptions(tmp_path, reports)

    assert result.configured is False
    assert result.total == 0
    assert result.by_rule == {}


# ---------------------------------------------------------------------------
# Task 4: CLI, JSON v1.0 contract, Zero-Audit Skip, LLM01, churn, sensors
# ---------------------------------------------------------------------------


def _git(repo: Path, args: Sequence[str], *, when: datetime = FIXED_NOW) -> str:
    iso = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(repo),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test Bot",
        "GIT_AUTHOR_EMAIL": "bot@example.invalid",
        "GIT_COMMITTER_NAME": "Test Bot",
        "GIT_COMMITTER_EMAIL": "bot@example.invalid",
        "GIT_AUTHOR_DATE": iso,
        "GIT_COMMITTER_DATE": iso,
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=15,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc.stdout


def _init_git_repo(repo: Path, *, branch: str = "main") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, ["init", "-b", branch])


def _commit_all(
    repo: Path,
    message: str,
    *,
    when: datetime = FIXED_NOW,
) -> str:
    _git(repo, ["add", "-A"], when=when)
    _git(repo, ["commit", "-m", message], when=when)
    return _git(repo, ["rev-parse", "HEAD"], when=when).strip()


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


class _FakeGitRunner:
    def __init__(
        self,
        responses: dict[tuple[str, ...], str | Exception],
        *,
        default: str = "",
    ) -> None:
        self._responses = responses
        self._default = default
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, repo_root: Path, args: Sequence[str]) -> str:
        key = tuple(args)
        self.calls.append(key)
        if key in self._responses:
            val = self._responses[key]
            if isinstance(val, Exception):
                raise val
            return val
        return self._default


def _base_fake_git(
    *,
    head_sha: str = "a" * 40,
    branch: str = "main",
    dirty: bool = False,
    shallow: bool = False,
    zero_audit_count: int = 0,
) -> dict[tuple[str, ...], str | Exception]:
    return {
        ("rev-parse", "--is-inside-work-tree"): "true\n",
        ("rev-parse", "HEAD"): f"{head_sha}\n",
        ("rev-parse", "--abbrev-ref", "HEAD"): f"{branch}\n",
        ("status", "--porcelain"): " M src/app.py\n" if dirty else "",
        ("rev-parse", "--is-shallow-repository"): "true\n" if shallow else "false\n",
        (
            "rev-list",
            "--count",
            f"--since={(FIXED_NOW - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "HEAD",
        ): f"{zero_audit_count}\n",
    }


def test_cli_json_end_to_end_exit_0_readonly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Req 2.1, 2.2: end-to-end CLI returns exit 0, valid JSON v1.0, and mutates 0 files."""
    repo = tmp_path / "sample-app"
    _init_git_repo(repo)
    _write(repo / "src" / "app.py", "def run() -> int:\n    return 1\n")
    _commit_all(repo, "feat: initial", when=FIXED_NOW - timedelta(days=2))
    before = _snapshot_tree(repo)

    rc = health_metrics.main(["--format", "json", "--repo-root", str(repo)], now_utc=FIXED_NOW)
    captured = capsys.readouterr()
    after = _snapshot_tree(repo)

    assert rc == 0
    assert captured.err == ""
    assert before == after
    payload = json.loads(captured.out)
    assert payload["schema_version"] == "1.0"
    assert payload["generated_at_utc"] == "2026-12-28T12:00:00Z"


def test_json_v1_schema_keys_and_types_frozen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Req 3.1, 3.2, 3.3: exact 9 root keys and frozen subkeys/types including detached HEAD."""
    repo = tmp_path / "frozen_repo"
    _init_git_repo(repo)
    _write(repo / "src" / "core.py", "def ok() -> bool:\n    return True\n")
    head = _commit_all(repo, "feat: core", when=FIXED_NOW - timedelta(days=1))
    _git(repo, ["checkout", "--detach", head])
    _write(repo / "untracked.txt", "dirty\n")

    rc = health_metrics.main(["--format", "json", "--repo-root", str(repo)], now_utc=FIXED_NOW)
    captured = capsys.readouterr()

    assert rc == 0
    payload = cast(dict[str, object], json.loads(captured.out))
    assert set(payload.keys()) == {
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
    assert payload["schema_version"] == "1.0"
    gen_at = payload["generated_at_utc"]
    assert isinstance(gen_at, str) and gen_at.endswith("Z")

    repo_obj = cast(dict[str, object], payload["repo"])
    assert set(repo_obj.keys()) == {
        "name",
        "head_sha",
        "branch",
        "is_dirty",
        "shallow_clone",
        "kit_version",
    }
    assert repo_obj["name"] == "frozen_repo"
    assert repo_obj["head_sha"] == head
    assert isinstance(repo_obj["head_sha"], str) and len(repo_obj["head_sha"]) == 40
    assert repo_obj["branch"] == "HEAD"
    assert repo_obj["is_dirty"] is True
    assert repo_obj["shallow_clone"] is False
    assert repo_obj["kit_version"] == doctor.KIT_VERSION

    activity = cast(dict[str, object], payload["activity"])
    assert set(activity.keys()) == {
        "zero_audit_days",
        "commits_in_zero_audit_window",
        "zero_audit_skip",
        "window_days",
        "prod_commits_in_window",
    }
    assert activity["zero_audit_days"] == 7
    assert activity["commits_in_zero_audit_window"] == 1
    assert activity["zero_audit_skip"] is False
    assert activity["window_days"] == 30
    assert activity["prod_commits_in_window"] == 1


def test_zero_audit_skip_short_circuits_before_walk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Req 2.3 (D5): --zero-audit-skip with 0 commits skips disk walk and churn git log."""
    _write(
        tmp_path / "harness.toml",
        """
[gardening.baseline]
max_waivers = 0

[[audit.exceptions]]
id = "CVE-2026-99999"
package = "pillow"
reason = "Expired waiver should be bypassed on zero-audit skip"
expires_at = "2026-01-01"
only_when_unfixed = true
""",
    )
    called = False

    def _boom(*args: object, **kwargs: object) -> object:
        nonlocal called
        called = True
        raise AssertionError("collect_suppressions must not be called on zero-audit skip")

    monkeypatch.setattr(health_metrics, "collect_suppressions", _boom)
    fake_git = _FakeGitRunner(_base_fake_git(shallow=True, zero_audit_count=0))

    rc = health_metrics.main(
        [
            "--format",
            "json",
            "--repo-root",
            str(tmp_path),
            "--zero-audit-skip",
            "--check-baseline",
            "--fail-on-expired-waiver",
        ],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    captured = capsys.readouterr()

    assert rc == 0
    assert called is False
    assert all(not (call and call[0] == "log") for call in fake_git.calls)
    payload = cast(dict[str, object], json.loads(captured.out))
    assert set(payload.keys()) == {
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
    repo_obj = cast(dict[str, object], payload["repo"])
    assert repo_obj["shallow_clone"] is True
    activity = cast(dict[str, object], payload["activity"])
    assert activity["zero_audit_skip"] is True
    assert activity["commits_in_zero_audit_window"] == 0
    assert activity["prod_commits_in_window"] == 0
    assert payload["baseline_check"] == {
        "enforced": False,
        "status": "not_configured",
        "regressions": [],
    }
    debt = cast(dict[str, object], payload["debt_stock"])
    assert cast(dict[str, object], debt["waivers"])["min_days_to_expiry"] is None
    assert cast(dict[str, object], debt["boundary_exceptions"])["configured"] is False
    sup = cast(dict[str, object], debt["suppressions"])
    assert sup["total"] == 0
    assert set(cast(dict[str, int], sup["by_kind"]).keys()) == {
        "py_noqa",
        "py_type_ignore",
        "py_pytest_skip_xfail",
        "js_eslint_disable",
        "ts_expect_error",
        "ts_ignore",
    }
    structural = cast(dict[str, object], payload["structural_health"])
    assert cast(dict[str, object], structural["large_files_reference"])["threshold_loc"] == 500


def test_check_baseline_shrink_only_pass_fail_and_not_configured(tmp_path: Path) -> None:
    """Req 2.4, 5.6: shrink-only baseline check covers pass, fail, not_configured, unenforced."""
    _write(tmp_path / "src" / "app.py", "a = 1  # no" + "qa\nb = 2  # no" + "qa\n")
    report = _write(
        tmp_path / "sensor.json",
        json.dumps({"source": "dep-check", "by_rule": {"cycle": 1}, "exceptions": 2}),
    )
    _write(
        tmp_path / "harness.toml",
        """
[[audit.exceptions]]
id = "CVE-2026-10001"
package = "pkg-a"
reason = "Approved temporary waiver"
expires_at = "2027-01-20"
only_when_unfixed = true

[[audit.exceptions]]
id = "CVE-2026-10002"
package = "pkg-b"
reason = "Approved temporary waiver"
expires_at = "2027-01-25"
only_when_unfixed = true
""",
    )
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))

    # Not configured -> exit 0 even with --check-baseline
    payload_nc, rc_nc = health_metrics.collect_health_metrics(
        tmp_path,
        check_baseline=True,
        sensor_reports=[report],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    assert rc_nc == 0
    assert payload_nc["baseline_check"] == {
        "enforced": False,
        "status": "not_configured",
        "regressions": [],
    }

    # Failing ceilings across all three metrics
    fail_cfg = _write(
        tmp_path / "fail.toml",
        """
[gardening.baseline]
max_waivers = 1
max_suppressions = 1
max_boundary_exceptions = 1

[[audit.exceptions]]
id = "CVE-2026-10001"
package = "pkg-a"
reason = "Approved temporary waiver"
expires_at = "2027-01-20"
only_when_unfixed = true

[[audit.exceptions]]
id = "CVE-2026-10002"
package = "pkg-b"
reason = "Approved temporary waiver"
expires_at = "2027-01-25"
only_when_unfixed = true
""",
    )
    # Without --check-baseline: status is "fail" but enforced=False and exit 0
    payload_unenforced, rc_unenforced = health_metrics.collect_health_metrics(
        tmp_path,
        config_path=fail_cfg,
        check_baseline=False,
        sensor_reports=[report],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    assert rc_unenforced == 0
    bc_unenforced = cast(dict[str, object], payload_unenforced["baseline_check"])
    assert bc_unenforced["enforced"] is False
    assert bc_unenforced["status"] == "fail"
    assert bc_unenforced["regressions"] == [
        {"metric": "waivers", "current": 2, "max_allowed": 1},
        {"metric": "suppressions", "current": 2, "max_allowed": 1},
        {"metric": "boundary_exceptions", "current": 2, "max_allowed": 1},
    ]

    # With --check-baseline: enforced=True and exit 1
    payload_fail, rc_fail = health_metrics.collect_health_metrics(
        tmp_path,
        config_path=fail_cfg,
        check_baseline=True,
        sensor_reports=[report],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    assert rc_fail == 1
    bc_fail = cast(dict[str, object], payload_fail["baseline_check"])
    assert bc_fail["enforced"] is True
    assert bc_fail["status"] == "fail"

    # Passing ceilings
    pass_cfg = _write(
        tmp_path / "pass.toml",
        """
[gardening.baseline]
max_waivers = 2
max_suppressions = 2
max_boundary_exceptions = 2

[[audit.exceptions]]
id = "CVE-2026-10001"
package = "pkg-a"
reason = "Approved temporary waiver"
expires_at = "2027-01-20"
only_when_unfixed = true

[[audit.exceptions]]
id = "CVE-2026-10002"
package = "pkg-b"
reason = "Approved temporary waiver"
expires_at = "2027-01-25"
only_when_unfixed = true
""",
    )
    payload_pass, rc_pass = health_metrics.collect_health_metrics(
        tmp_path,
        config_path=pass_cfg,
        check_baseline=True,
        sensor_reports=[report],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    assert rc_pass == 0
    assert payload_pass["baseline_check"] == {
        "enforced": True,
        "status": "pass",
        "regressions": [],
    }


def test_fail_on_expired_waiver_returns_exit_1_with_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Req 2.5: expired waiver (-1d) returns exit 1 with full JSON; 0d returns exit 0."""
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))
    expired_cfg = _write(
        tmp_path / "expired.toml",
        """
[[audit.exceptions]]
id = "CVE-2026-50001"
package = "requests"
reason = "Expired waiver test case"
expires_at = "2026-12-27"
only_when_unfixed = true
""",
    )
    rc_exp = health_metrics.main(
        [
            "--format",
            "json",
            "--repo-root",
            str(tmp_path),
            "--config",
            str(expired_cfg),
            "--fail-on-expired-waiver",
        ],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    out_exp = capsys.readouterr()
    assert rc_exp == 1
    payload_exp = cast(dict[str, object], json.loads(out_exp.out))
    assert (
        cast(dict[str, object], cast(dict[str, object], payload_exp["debt_stock"])["waivers"])[
            "expired"
        ]
        == 1
    )

    valid_today_cfg = _write(
        tmp_path / "today.toml",
        """
[[audit.exceptions]]
id = "CVE-2026-50002"
package = "requests"
reason = "Valid on expiry day"
expires_at = "2026-12-28"
only_when_unfixed = true
""",
    )
    rc_ok = health_metrics.main(
        [
            "--format",
            "json",
            "--repo-root",
            str(tmp_path),
            "--config",
            str(valid_today_cfg),
            "--fail-on-expired-waiver",
        ],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    out_ok = capsys.readouterr()
    assert rc_ok == 0
    payload_ok = cast(dict[str, object], json.loads(out_ok.out))
    assert (
        cast(dict[str, object], cast(dict[str, object], payload_ok["debt_stock"])["waivers"])[
            "expired"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "case",
    [
        "unknown_flag",
        "bad_format",
        "missing_repo",
        "non_git_dir",
        "empty_git_repo",
        "invalid_toml",
        "missing_config",
        "git_timeout",
        "git_nonzero",
    ],
)
def test_fail_closed_exit_2_on_cli_config_git_and_report_errors(
    tmp_path: Path,
    case: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Req 2.6: all invalid CLI/repo/config/git errors return exit 2 with empty stdout."""
    repo = tmp_path / "repo"
    repo.mkdir()
    runner: _FakeGitRunner | None = None
    argv: list[str]

    if case == "unknown_flag":
        argv = ["--format", "json", "--repo-root", str(repo), "--nope"]
    elif case == "bad_format":
        argv = ["--format", "yaml", "--repo-root", str(repo)]
    elif case == "missing_repo":
        argv = ["--format", "json", "--repo-root", str(tmp_path / "does-not-exist")]
    elif case == "non_git_dir":
        argv = ["--format", "json", "--repo-root", str(repo)]
    elif case == "empty_git_repo":
        _init_git_repo(repo)
        argv = ["--format", "json", "--repo-root", str(repo)]
    elif case == "invalid_toml":
        _write(repo / "harness.toml", "[gardening\nwindow_days = bad")
        runner = _FakeGitRunner(_base_fake_git(zero_audit_count=1))
        argv = ["--format", "json", "--repo-root", str(repo)]
    elif case == "missing_config":
        runner = _FakeGitRunner(_base_fake_git(zero_audit_count=1))
        argv = [
            "--format",
            "json",
            "--repo-root",
            str(repo),
            "--config",
            str(repo / "no-such.toml"),
        ]
    elif case == "git_timeout":
        runner = _FakeGitRunner(
            {
                ("rev-parse", "--is-inside-work-tree"): subprocess.TimeoutExpired(
                    cmd=["git"], timeout=15
                )
            }
        )
        argv = ["--format", "json", "--repo-root", str(repo)]
    else:
        runner = _FakeGitRunner(
            {
                ("rev-parse", "--is-inside-work-tree"): health_metrics.HealthMetricsError(
                    "git command failed (exit 128)"
                )
            }
        )
        argv = ["--format", "json", "--repo-root", str(repo)]

    before = _snapshot_tree(tmp_path)
    if runner is not None:
        rc = health_metrics.main(argv, now_utc=FIXED_NOW, git_runner=runner)
    else:
        rc = health_metrics.main(argv, now_utc=FIXED_NOW)
    captured = capsys.readouterr()
    after = _snapshot_tree(tmp_path)

    assert rc == 2
    assert captured.out == ""
    assert captured.err.strip() != ""
    assert before == after


def test_llm01_zero_free_text_in_stdout_and_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Req 3.4, 3.5: sentinel free text never leaks via stdout or git stderr."""
    repo = tmp_path / "unsafe;repo name"
    _init_git_repo(repo)
    _write(
        repo / "harness.toml",
        f"""
[[audit.exceptions]]
id = "CVE-2026-77777"
package = "pillow"
reason = "{SENTINEL}"
expires_at = "2027-01-15"
only_when_unfixed = true
adr = "docs/adr/{SENTINEL}.md"
""",
    )
    _write(
        repo / "src" / "app.py",
        "x = 1  # no" + f"qa: E501 {SENTINEL}\n",
    )
    _write(
        repo / "src" / "ui.ts",
        f"// eslint-disable-next-line no-any {SENTINEL}\nconst a = 1;\n",
    )
    _commit_all(repo, f"feat: change {SENTINEL}", when=FIXED_NOW - timedelta(days=1))
    _git(repo, ["checkout", "-b", "feat/safe_branch"])

    rc = health_metrics.main(["--format", "json", "--repo-root", str(repo)], now_utc=FIXED_NOW)
    captured = capsys.readouterr()

    assert rc == 0
    assert SENTINEL not in captured.out
    assert SENTINEL not in captured.err
    payload = cast(dict[str, object], json.loads(captured.out))
    repo_obj = cast(dict[str, object], payload["repo"])
    name = cast(str, repo_obj["name"])
    assert ";" not in name
    assert " " not in name
    assert "\\" not in name

    # Git stderr must never leak on failure.
    def _fake_subprocess_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["git"],
            returncode=128,
            stdout="",
            stderr=f"fatal: {SENTINEL}",
        )

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)
    rc_err = health_metrics.main(["--format", "json", "--repo-root", str(repo)], now_utc=FIXED_NOW)
    captured_err = capsys.readouterr()
    assert rc_err == 2
    assert captured_err.out == ""
    assert SENTINEL not in captured_err.err


def test_churn_hotspots_prod_only_ordering_and_reverts(tmp_path: Path) -> None:
    """Req 5.1, 5.2: prod-only churn, prod_exclude additive, prod_include, reverts, ordering."""
    repo = tmp_path / "churn-app"
    _init_git_repo(repo)
    _write(repo / "src" / "a.py", "a = 1  # no" + "qa\n" + "x = 2\n")
    _write(repo / "src" / "b.py", "b = 1\n")
    _write(repo / "src" / "c.py", "c = 1\n")
    _write(repo / "src" / "vendor_gen.py", "g = 1\n")
    _write(repo / "tests" / "test_a.py", "def test_ok() -> None:\n    assert True\n")
    _write(repo / "docs" / "guide.md", "# guide\n")
    _write(repo / "uv.lock", "version = 1\n")
    _commit_all(repo, "feat: baseline", when=FIXED_NOW - timedelta(days=5))

    # Extra churn on b.py and a.py (both 2 commits; b.py has more churn so ranks first).
    _write(repo / "src" / "b.py", "b = 1\nb2 = 2\nb3 = 3\nb4 = 4\n")
    _write(repo / "src" / "a.py", "a = 1  # no" + "qa\n" + "x = 2\nx2 = 3\n")
    _write(repo / "tests" / "test_a.py", "def test_ok() -> None:\n    assert 1 == 1\n")
    _commit_all(repo, 'Revert "feat: experimental"', when=FIXED_NOW - timedelta(days=3))

    # Third commit touching c.py and vendor_gen.py with revert: prefix.
    _write(repo / "src" / "c.py", "c = 1\nc2 = 2\n")
    _write(repo / "src" / "vendor_gen.py", "g = 1\ng2 = 2\n")
    _commit_all(repo, "revert: drop vendor tweak", when=FIXED_NOW - timedelta(days=2))

    cfg = _write(
        repo / "harness.toml",
        """
[gardening]
prod_exclude = ["src/vendor_gen.py"]
top_hotspots = 2
""",
    )
    payload, rc = health_metrics.collect_health_metrics(repo, config_path=cfg, now_utc=FIXED_NOW)

    assert rc == 0
    churn = cast(dict[str, object], payload["churn_hotspots"])
    assert (
        churn["prod_files_scanned"] == 3
    )  # a.py, b.py, c.py (vendor_gen, tests, docs, lock excluded)
    assert churn["prod_files_changed_in_window"] == 3
    assert churn["reverts_in_window"] == 2
    hotspots = cast(list[dict[str, object]], churn["hotspots"])
    assert len(hotspots) == 2
    assert [h["path"] for h in hotspots] == ["src/b.py", "src/a.py"]
    for h in hotspots:
        assert set(h.keys()) == {
            "path",
            "commits",
            "lines_added",
            "lines_deleted",
            "churn_total",
            "loc",
            "suppressions_count",
        }
        assert h["churn_total"] == cast(int, h["lines_added"]) + cast(int, h["lines_deleted"])
    assert hotspots[0]["commits"] == 2
    assert hotspots[0]["churn_total"] == 4
    assert hotspots[0]["loc"] == 4
    assert hotspots[0]["suppressions_count"] == 0
    assert hotspots[1]["commits"] == 2
    assert hotspots[1]["churn_total"] == 3
    assert hotspots[1]["suppressions_count"] == 1

    # Restrict via prod_include
    inc_cfg = _write(
        repo / "inc.toml",
        """
[gardening]
prod_include = ["src/a.py"]
""",
    )
    inc_payload, inc_rc = health_metrics.collect_health_metrics(
        repo, config_path=inc_cfg, now_utc=FIXED_NOW
    )
    assert inc_rc == 0
    inc_churn = cast(dict[str, object], inc_payload["churn_hotspots"])
    assert inc_churn["prod_files_scanned"] == 1
    assert [h["path"] for h in cast(list[dict[str, object]], inc_churn["hotspots"])] == ["src/a.py"]


def test_large_files_reference_over_500_loc_is_auxiliary(tmp_path: Path) -> None:
    """Req 5.3: prod files with >500 LOC appear sorted; 500 LOC and tests do not."""
    _write(tmp_path / "src" / "exact_500.py", "\n".join(f"v{i} = {i}" for i in range(500)) + "\n")
    _write(tmp_path / "src" / "big_501.py", "\n".join(f"v{i} = {i}" for i in range(501)) + "\n")
    _write(tmp_path / "src" / "bigger_520.py", "\n".join(f"v{i} = {i}" for i in range(520)) + "\n")
    _write(tmp_path / "tests" / "test_huge.py", "\n".join(f"v{i} = {i}" for i in range(600)) + "\n")
    cfg = _write(
        tmp_path / "harness.toml",
        """
[gardening.baseline]
max_waivers = 0
max_suppressions = 0
max_boundary_exceptions = 0
""",
    )
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))

    payload, rc = health_metrics.collect_health_metrics(
        tmp_path,
        config_path=cfg,
        check_baseline=True,
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )

    assert rc == 0
    structural = cast(dict[str, object], payload["structural_health"])
    large = cast(dict[str, object], structural["large_files_reference"])
    assert large == {
        "threshold_loc": 500,
        "count": 2,
        "paths_over_threshold": ["src/bigger_520.py", "src/big_501.py"],
    }
    assert payload["baseline_check"] == {
        "enforced": True,
        "status": "pass",
        "regressions": [],
    }


def test_sensor_report_aggregation_and_validation(tmp_path: Path) -> None:
    """Req 5.4: aggregate multiple reports into sensor_violations and boundary_exceptions."""
    r1 = _write(
        tmp_path / "r1.json",
        json.dumps({"source": "ruff-ci", "by_rule": {"E501": 3, "B006": 1}, "exceptions": 1}),
    )
    r2 = _write(
        tmp_path / "r2.json",
        json.dumps({"source": "eslint-ci", "by_rule": {"E501": 2, "no-any": 4}, "exceptions": 2}),
    )
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))

    payload, rc = health_metrics.collect_health_metrics(
        tmp_path,
        sensor_reports=[r2, r1],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )

    assert rc == 0
    structural = cast(dict[str, object], payload["structural_health"])
    assert structural["sensor_violations"] == {
        "sources": ["eslint-ci", "ruff-ci"],
        "total": 10,
        "by_rule": {"B006": 1, "E501": 5, "no-any": 4},
    }
    boundary = cast(
        dict[str, object], cast(dict[str, object], payload["debt_stock"])["boundary_exceptions"]
    )
    assert boundary["configured"] is True
    assert boundary["total"] == 3
    assert boundary["by_rule"] == {"report:eslint-ci": 2, "report:ruff-ci": 1}


@pytest.mark.parametrize(
    "bad_kind",
    [
        "missing",
        "oversized",
        "bad_utf8",
        "bad_json",
        "not_object",
        "extra_key",
        "missing_key",
        "bad_source",
        "bad_rule_id",
        "bool_rule_value",
        "negative_rule_value",
        "bool_exceptions",
        "negative_exceptions",
    ],
)
def test_sensor_report_rejects_invalid_inputs(tmp_path: Path, bad_kind: str) -> None:
    """Req 5.4 / 2.6: parse_sensor_report fails closed on every schema violation."""
    path = tmp_path / f"{bad_kind}.json"
    if bad_kind == "missing":
        pass
    elif bad_kind == "oversized":
        path.write_bytes(b" " * (1_048_576 + 1))
    elif bad_kind == "bad_utf8":
        path.write_bytes(b"\xff\xfe")
    elif bad_kind == "bad_json":
        path.write_text("{not-json", encoding="utf-8")
    elif bad_kind == "not_object":
        path.write_text("[]", encoding="utf-8")
    elif bad_kind == "extra_key":
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {}, "exceptions": 0, "extra": 1}),
            encoding="utf-8",
        )
    elif bad_kind == "missing_key":
        path.write_text(json.dumps({"source": "s1", "by_rule": {}}), encoding="utf-8")
    elif bad_kind == "bad_source":
        path.write_text(
            json.dumps({"source": "bad/source!", "by_rule": {}, "exceptions": 0}),
            encoding="utf-8",
        )
    elif bad_kind == "bad_rule_id":
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {"bad rule!": 1}, "exceptions": 0}),
            encoding="utf-8",
        )
    elif bad_kind == "bool_rule_value":
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {"R1": True}, "exceptions": 0}),
            encoding="utf-8",
        )
    elif bad_kind == "negative_rule_value":
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {"R1": -1}, "exceptions": 0}),
            encoding="utf-8",
        )
    elif bad_kind == "bool_exceptions":
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {}, "exceptions": False}),
            encoding="utf-8",
        )
    else:
        path.write_text(
            json.dumps({"source": "s1", "by_rule": {}, "exceptions": -2}),
            encoding="utf-8",
        )

    with pytest.raises(health_metrics.HealthMetricsError):
        health_metrics.parse_sensor_report(path)


def test_sensor_report_rejects_duplicate_source_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Req 5.4 / 2.6: duplicate report source returns exit 2 with empty stdout."""
    r1 = _write(tmp_path / "a.json", json.dumps({"source": "dup", "by_rule": {}, "exceptions": 0}))
    r2 = _write(tmp_path / "b.json", json.dumps({"source": "dup", "by_rule": {}, "exceptions": 0}))
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))

    rc = health_metrics.main(
        [
            "--format",
            "json",
            "--repo-root",
            str(tmp_path),
            "--sensor-report",
            str(r1),
            "--sensor-report",
            str(r2),
        ],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    captured = capsys.readouterr()

    assert rc == 2
    assert captured.out == ""
    assert "duplicate" in captured.err.lower()


def test_gardening_activity_branches_headers_and_budget(tmp_path: Path) -> None:
    """Req 5.5: gardening commits from branch prefix & conventional header with exact medians."""
    repo = tmp_path / "garden-app"
    _init_git_repo(repo)
    _write(repo / "src" / "main.py", "m = 1\n")
    _commit_all(repo, "feat: initial base", when=FIXED_NOW - timedelta(days=10))

    # Branch commit (2 files, 4 lines -> within budget 4 files / 10 lines).
    _git(repo, ["checkout", "-b", "gardening/tidy-helpers"])
    _write(repo / "src" / "h1.py", "a = 1\nb = 2\n")
    _write(repo / "src" / "h2.py", "c = 3\nd = 4\n")
    _commit_all(repo, "refactor: split helpers", when=FIXED_NOW - timedelta(days=3))

    # Back to main: add conventional gardening commit exceeding max_lines_per_commit (12 > 10).
    _git(repo, ["checkout", "main"])
    _write(repo / "src" / "big.py", "\n".join(f"x{i} = {i}" for i in range(12)) + "\n")
    _commit_all(
        repo,
        f"chore(gardening): cleanup {SENTINEL}",
        when=FIXED_NOW - timedelta(days=1),
    )

    cfg = _write(
        repo / "harness.toml",
        """
[gardening]
gardening_branch_prefixes = ["gardening/"]
max_files_per_commit = 4
max_lines_per_commit = 10
""",
    )
    payload, rc = health_metrics.collect_health_metrics(repo, config_path=cfg, now_utc=FIXED_NOW)

    assert rc == 0
    assert SENTINEL not in json.dumps(payload)
    assert payload["gardening_activity"] == {
        "commits_in_window": 2,
        "median_files_per_commit": 1.5,
        "median_lines_per_commit": 8.0,
        "commits_over_budget": 1,
    }


# ---------------------------------------------------------------------------
# Audit hardening regression tests (ReDoS, Unicode LLM01, stack-agnostic, git)
# ---------------------------------------------------------------------------


_HM_NS = vars(health_metrics)
_MATCHES_ANY_GLOB = cast(Callable[[str, Sequence[str]], bool], _HM_NS["_matches_any_glob"])
_IS_SAFE_REL_POSIX = cast(Callable[[str], bool], _HM_NS["_is_safe_rel_posix"])
_ASSERT_LLM01_SAFE_VALUE = cast(Callable[[object], None], _HM_NS["_assert_llm01_safe_value"])
_RUN_GIT = cast(Callable[[Path, Sequence[str]], str], _HM_NS["_run_git"])


@pytest.mark.parametrize("pattern", ["[z-a]", "[]", "[unclosed"])
def test_glob_malformed_char_classes_fail_safe_without_regex_error(
    tmp_path: Path, pattern: str
) -> None:
    """LLM10 / fail-closed: malformed glob classes never raise re.error or leak traceback."""
    gardening = config.GardeningSettings(prod_exclude=(pattern,))

    assert health_metrics.is_prod_file("src/app.py", gardening) is True
    assert _MATCHES_ANY_GLOB("src/app.py", (pattern,)) is False

    _write(tmp_path / "src" / "app.py", "x = 1\n")
    cfg = _write(
        tmp_path / "harness.toml",
        f'[gardening]\nprod_exclude = ["{pattern}"]\n',
    )
    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))

    payload, rc = health_metrics.collect_health_metrics(
        tmp_path,
        config_path=cfg,
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )

    assert rc == 0
    churn = cast(dict[str, object], payload["churn_hotspots"])
    assert churn["prod_files_scanned"] == 1


def test_glob_adversarial_starstar_redos_returns_false_instantly() -> None:
    """LLM10: adversarial repeated **/ glob runs in polynomial time without ReDoS."""
    adversarial_pattern = "**/" * 15 + "nope.py"
    adversarial_path = "a/" * 25 + "x.py"

    assert _MATCHES_ANY_GLOB(adversarial_path, (adversarial_pattern,)) is False
    # Verify valid character classes and wildcards still match accurately.
    assert _MATCHES_ANY_GLOB("src/a1.py", ("src/[a-z][0-9].py",)) is True
    assert _MATCHES_ANY_GLOB("src/9a.py", ("src/[!0-9]?.py",)) is False
    assert _MATCHES_ANY_GLOB("src/aa.py", ("src/[!0-9]?.py",)) is True


@pytest.mark.parametrize(
    "bad_char",
    [
        "\u202e",  # BiDi RLO (Cf)
        "\u200b",  # Zero-width space (Cf)
        "\U000e0041",  # Unicode Tag (Cf)
        "\u0085",  # C1 NEL (Cc)
        "\\",  # Backslash
    ],
    ids=["bidi-rlo", "zwsp", "unicode-tag", "c1-nel", "backslash"],
)
def test_llm01_rejects_invisible_bidi_c1_and_tag_unicode(bad_char: str) -> None:
    """LLM01 / ASI01: invisible, BiDi, C1, Tag Unicode and backslash are rejected."""
    assert _IS_SAFE_REL_POSIX(f"src/file{bad_char}name.py") is False
    with pytest.raises(health_metrics.HealthMetricsError):
        _ASSERT_LLM01_SAFE_VALUE(f"value{bad_char}tail")


def test_collect_suppressions_skips_unsafe_unicode_and_backslash_paths(tmp_path: Path) -> None:
    """LLM01 / ASI01: unsafe filenames are skipped without crashing or leaking into output."""
    repo = tmp_path / "unicode-repo"
    _init_git_repo(repo)
    big_body = "\n".join(f"x{i} = {i}" for i in range(505)) + "\n"
    _write(repo / "src" / "clean.py", big_body)

    unsafe_names = [
        "src/bidi_\u202e_evil.py",
        "src/zwsp_\u200b_evil.py",
    ]
    if os.sep != "\\":
        unsafe_names.append("src/back\\slash.py")
    created_unsafe: list[str] = []
    for rel in unsafe_names:
        try:
            _write(repo / rel, "a = 1  # no" + "qa\n" + big_body)
        except OSError:
            continue
        created_unsafe.append(rel)
    assert len(created_unsafe) >= 2

    _commit_all(repo, "feat: add files", when=FIXED_NOW - timedelta(days=1))

    summary = health_metrics.collect_suppressions(repo, config.GardeningSettings())
    assert list(summary.prod_files_loc.keys()) == ["src/clean.py"]
    assert summary.per_file_counts == {}

    payload, rc = health_metrics.collect_health_metrics(repo, now_utc=FIXED_NOW)
    assert rc == 0
    structural = cast(dict[str, object], payload["structural_health"])
    large = cast(dict[str, object], structural["large_files_reference"])
    assert large["paths_over_threshold"] == ["src/clean.py"]
    churn = cast(dict[str, object], payload["churn_hotspots"])
    hotspots = cast(list[dict[str, object]], churn["hotspots"])
    assert [h["path"] for h in hotspots] == ["src/clean.py"]


def test_stack_agnostic_prod_files_scanned_loc_and_large_files_skip_binary(
    tmp_path: Path,
) -> None:
    """Stack-agnostic prod walk counts Go/SQL LOC, populates hotspots/large_files, skips binary."""
    repo = tmp_path / "polyglot-app"
    _init_git_repo(repo)
    go_body = "package main\n" + "\n".join(f"var v{i} = {i}" for i in range(504)) + "\n"
    sql_body = "\n".join(f"SELECT {i};" for i in range(20)) + "\n"
    _write(repo / "cmd" / "server" / "main.go", go_body)
    _write(repo / "sql" / "report.sql", sql_body)
    bin_path = repo / "assets" / "logo.bin"
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    bin_path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00IHDR" + b"\x00" * 64)
    _commit_all(repo, "feat: polyglot service", when=FIXED_NOW - timedelta(days=2))

    payload, rc = health_metrics.collect_health_metrics(repo, now_utc=FIXED_NOW)

    assert rc == 0
    churn = cast(dict[str, object], payload["churn_hotspots"])
    assert churn["prod_files_scanned"] == 2
    assert cast(int, churn["prod_files_scanned"]) >= cast(
        int, churn["prod_files_changed_in_window"]
    )
    hotspots = cast(list[dict[str, object]], churn["hotspots"])
    by_path = {cast(str, h["path"]): h for h in hotspots}
    assert "cmd/server/main.go" in by_path
    assert by_path["cmd/server/main.go"]["loc"] == 505
    assert "sql/report.sql" in by_path
    assert by_path["sql/report.sql"]["loc"] == 20
    structural = cast(dict[str, object], payload["structural_health"])
    large = cast(dict[str, object], structural["large_files_reference"])
    assert large["count"] == 1
    assert large["paths_over_threshold"] == ["cmd/server/main.go"]


def test_gardening_activity_checkout_on_gardening_branch_excludes_main_commits(
    tmp_path: Path,
) -> None:
    """Scenario A: checkout on gardening/* counts only branch commits, never main commits."""
    repo = tmp_path / "garden-checkout"
    _init_git_repo(repo)
    for idx in range(5):
        _write(
            repo / "src" / f"main_{idx}.py",
            "\n".join(f"m{idx}_{line} = {line}" for line in range(200)) + "\n",
        )
        _commit_all(
            repo,
            f"feat: main change {idx}",
            when=FIXED_NOW - timedelta(days=10 - idx),
        )

    _git(repo, ["checkout", "-b", "gardening/small-fix"])
    _write(repo / "src" / "small.py", "fixed = 1\n")
    _commit_all(repo, "refactor: tiny tweak", when=FIXED_NOW - timedelta(days=1))

    payload, rc = health_metrics.collect_health_metrics(repo, now_utc=FIXED_NOW)

    assert rc == 0
    assert payload["gardening_activity"] == {
        "commits_in_window": 1,
        "median_files_per_commit": 1.0,
        "median_lines_per_commit": 1.0,
        "commits_over_budget": 0,
    }


def test_gardening_activity_merge_commit_after_branch_deletion_counts_diff(
    tmp_path: Path,
) -> None:
    """Scenario B: --no-ff merge of gardening/* after branch deletion measures merge diff."""
    repo = tmp_path / "garden-merge"
    _init_git_repo(repo)
    _write(repo / "src" / "base.py", "base = 1\n")
    _commit_all(repo, "feat: base", when=FIXED_NOW - timedelta(days=10))

    _git(repo, ["checkout", "-b", "gardening/big-fix"])
    _write(repo / "src" / "part1.py", "\n".join(f"p1_{i} = {i}" for i in range(75)) + "\n")
    _write(repo / "src" / "part2.py", "\n".join(f"p2_{i} = {i}" for i in range(75)) + "\n")
    _commit_all(repo, "refactor: large sweep", when=FIXED_NOW - timedelta(days=3))

    _git(repo, ["checkout", "main"])
    _git(
        repo,
        ["merge", "--no-ff", "gardening/big-fix", "-m", "Merge branch 'gardening/big-fix'"],
        when=FIXED_NOW - timedelta(days=2),
    )
    _git(repo, ["branch", "-d", "gardening/big-fix"])

    payload, rc = health_metrics.collect_health_metrics(repo, now_utc=FIXED_NOW)

    assert rc == 0
    assert payload["gardening_activity"] == {
        "commits_in_window": 1,
        "median_files_per_commit": 2.0,
        "median_lines_per_commit": 150.0,
        "commits_over_budget": 1,
    }


@pytest.mark.parametrize("rel_cfg", [".harness/config.toml", "harness.toml"])
def test_load_project_config_rejects_symlink_escaping_repo_root(
    tmp_path: Path,
    rel_cfg: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Config symlink escaping repo_root fails closed with HealthMetricsError / exit 2."""
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.toml"
    outside.write_text('[project]\nname = "outside"\n', encoding="utf-8")

    link = repo / rel_cfg
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(outside)
    except OSError:
        link.write_text('[project]\nname = "outside"\n', encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        orig_resolve = Path.resolve
        outside_resolved = orig_resolve(outside)

        def fake_is_symlink(self: Path) -> bool:
            return self == link or orig_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            return outside_resolved if self == link else orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(health_metrics.HealthMetricsError, match="config"):
        health_metrics.load_project_config(repo)

    fake_git = _FakeGitRunner(_base_fake_git(zero_audit_count=1))
    rc = health_metrics.main(
        ["--format", "json", "--repo-root", str(repo)],
        now_utc=FIXED_NOW,
        git_runner=fake_git,
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""


def test_parse_sensor_report_uses_bounded_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """parse_sensor_report reads at most MAX_SENSOR_REPORT_BYTES + 1 bytes."""
    report = _write(
        tmp_path / "report.json",
        json.dumps({"source": "s1", "by_rule": {}, "exceptions": 0}),
    )
    read_sizes: list[int] = []

    class _BoundedStream:
        def __enter__(self) -> _BoundedStream:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self, size: int = -1) -> bytes:
            read_sizes.append(size)
            limit = health_metrics.MAX_SENSOR_REPORT_BYTES + 1
            return b" " * (limit if size < 0 else min(size, limit))

    real_open = Path.open

    def _fake_open(self: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        if self == report and "b" in mode:
            return _BoundedStream()
        return cast(object, real_open(self, mode))  # only reached for non-matching paths

    monkeypatch.setattr(Path, "open", _fake_open)

    with pytest.raises(health_metrics.HealthMetricsError, match="1 MiB"):
        health_metrics.parse_sensor_report(report)

    assert read_sizes == [health_metrics.MAX_SENSOR_REPORT_BYTES + 1]


def test_monorepo_subpackage_test_dirs_excluded_from_prod_and_classified_as_tests(
    tmp_path: Path,
) -> None:
    """Monorepo subpackage test/ and tests/ paths are excluded from prod and counted as tests."""
    gardening = config.GardeningSettings()
    for rel in ("packages/web/test/smoke.mjs", "packages/api/tests/helper.py"):
        assert health_metrics.is_prod_file(rel, gardening) is False
        assert health_metrics.is_test_file(rel) is True

    big_js = "// eslint-disable-next-line no-console\n" + "\n".join(
        f"const x{i} = {i};" for i in range(510)
    )
    _write(tmp_path / "packages" / "web" / "test" / "smoke.mjs", big_js + "\n")
    _write(
        tmp_path / "packages" / "api" / "tests" / "helper.py",
        "x = 1  # no" + "qa\n",
    )
    _write(tmp_path / "packages" / "api" / "src" / "main.py", "def run() -> int:\n    return 1\n")

    summary = health_metrics.collect_suppressions(tmp_path, gardening)
    assert list(summary.prod_files_loc.keys()) == ["packages/api/src/main.py"]
    assert summary.test_files_with_suppressions == 2
    assert summary.prod_files_with_suppressions == 0


def test_run_git_disables_external_diff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """_run_git passes -c diff.external= and shell=False."""
    recorded: list[tuple[list[str], bool]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded.append((list(cmd), bool(kwargs.get("shell", False))))
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    out = _RUN_GIT(tmp_path, ["status", "--porcelain"])

    assert out == "ok\n"
    assert len(recorded) == 1
    cmd, shell_flag = recorded[0]
    assert shell_flag is False
    c_idx = cmd.index("-C")
    assert "diff.external=" in cmd[:c_idx]
