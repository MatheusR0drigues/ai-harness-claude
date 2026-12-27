"""Deterministic unit tests for the `check_test_integrity.py` sensor."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import check_test_integrity
import config
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "harness" / "packs" / "python" / "scripts" / "check_test_integrity.py"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        shell=False,
        timeout=15,
    )


def _init_git_repo(repo: Path, files: dict[str, str]) -> None:
    _git(repo, "init")
    for rel, content in files.items():
        _write(repo / rel, content)
    _git(repo, "add", ".")
    _git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "initial commit",
    )


def test_stdlib_only_no_third_party_imports() -> None:
    assert SCRIPT_PATH.is_file(), f"Missing sensor script: {SCRIPT_PATH}"
    tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"), filename=str(SCRIPT_PATH))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])

    third_party = sorted(name for name in imported if name not in sys.stdlib_module_names)
    assert third_party == []


def test_detects_unjustified_skips_xfail_noqa_and_type_ignore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_source = "\n".join(
        [
            "import pytest",
            "import pytest as pt",
            "from pytest import mark as m",
            "",
            "@pytest.mark.skip",
            "def test_bare_skip() -> None:",
            "    assert True",
            "",
            "@pytest.mark.skip()",
            "def test_empty_call_skip() -> None:",
            "    assert True",
            "",
            "@pytest.mark.skipif(True)",
            "def test_skipif_no_reason() -> None:",
            "    assert True",
            "",
            "@pytest.mark.xfail",
            "def test_xfail_no_reason() -> None:",
            "    assert True",
            "",
            "@pt.mark.skip(reason='todo')",
            "def test_alias_short_skip() -> None:",
            "    assert True",
            "",
            "@m.xfail()  # short",
            "def test_alias_short_xfail() -> None:",
            "    assert True",
            "",
            "def test_comments() -> None:",
            "    x = 1  # noqa",
            "    y = 2  # noqa: E501",
            "    z = 3  # noqa: E501  # tiny",
            "    a = 4  # type: ignore",
            "    b = 5  # type: ignore[arg-type]",
            "    c = 6  # type: ignore[arg-type]  # brief",
            "    assert (x, y, z, a, b, c)",
            "",
        ]
    )
    _write(tmp_path / "tests" / "test_bad.py", bad_source)

    code = check_test_integrity.main([], tmp_path)
    out = capsys.readouterr().out

    assert code == 1
    expected_rules = [
        (5, "unjustified-skip"),
        (9, "unjustified-skip"),
        (13, "unjustified-skip"),
        (17, "unjustified-xfail"),
        (21, "unjustified-skip"),
        (25, "unjustified-xfail"),
        (30, "unjustified-noqa"),
        (31, "unjustified-noqa"),
        (32, "unjustified-noqa"),
        (33, "unjustified-type-ignore"),
        (34, "unjustified-type-ignore"),
        (35, "unjustified-type-ignore"),
    ]
    for lineno, rule in expected_rules:
        pattern = re.compile(rf"tests/test_bad\.py:{lineno}: \[{re.escape(rule)}\] .+")
        assert pattern.search(out), f"Missing {lineno}: [{rule}] in:\n{out}"


def test_accepts_justified_markers_and_ignores_string_literals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_source = "\n".join(
        [
            '"""Docstring mentioning @pytest.mark.skip, # noqa and # type: ignore."""',
            "import pytest",
            "import pytest as pt",
            "from pytest import mark as m",
            "",
            'SAMPLE_TEXT = "@pytest.mark.xfail\\n# noqa: E501\\n# type: ignore[misc]"',
            "",
            '@pytest.mark.skip(reason="Pending upstream fix tracked in issue 123")',
            "def test_reason_kwarg() -> None:",
            "    assert True",
            "",
            "@pt.mark.skipif(True)  # Platform lacks symlink support here",
            "def test_inline_skipif_comment() -> None:",
            "    assert True",
            "",
            "# Known parser edge case documented in ADR-0001",
            "@m.xfail()",
            "def test_preceding_comment_xfail() -> None:",
            "    assert True",
            "",
            "def test_justified_suppressions() -> None:",
            "    # Re-exported binding needed by external caller",
            "    first = 1  # noqa: F401",
            "    second = 2  # noqa: E501 - long fixture payload url",
            "    # Dynamic test stub omits full protocol shape",
            "    third = 3  # type: ignore[arg-type]",
            "    fourth = 4  # type: ignore[misc]  # adapter matches runtime duck type",
            "    assert (first, second, third, fourth, SAMPLE_TEXT)",
            "",
        ]
    )
    _write(tmp_path / "tests" / "test_clean.py", clean_source)

    code = check_test_integrity.main([], tmp_path)
    out = capsys.readouterr().out

    assert code == 0
    assert "TEST INTEGRITY PASSED" in out


def test_exit_code_2_on_missing_path_bad_flag_invalid_toml_and_malicious_base_ref(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_file = _write(
        tmp_path / "tests" / "test_ok.py",
        "def test_ok() -> None:\n    assert True\n",
    )
    original_bytes = clean_file.read_bytes()

    assert check_test_integrity.main(["tests/missing.py"], tmp_path) == 2
    assert "missing.py" in capsys.readouterr().out

    assert check_test_integrity.main(["--unknown-flag"], tmp_path) == 2
    assert "unknown-flag" in capsys.readouterr().out

    config_file = _write(tmp_path / "harness.toml", "[test_integrity]\ninclude = [\n")
    assert check_test_integrity.main([], tmp_path) == 2
    assert "HARNESS CONFIG INVALID" in capsys.readouterr().out

    _write(tmp_path / "harness.toml", '[test_integrity]\nunknown_key = ["x"]\n')
    assert check_test_integrity.main([], tmp_path) == 2
    assert "unknown_key" in capsys.readouterr().out

    config_file.unlink()
    # Outside a Git repository, --base-ref must exit 2 without touching files.
    assert check_test_integrity.main(["--base-ref", "HEAD"], tmp_path) == 2
    assert capsys.readouterr().out.strip() != ""

    # Inside a Git repository, malicious and non-existent refs must exit 2.
    _init_git_repo(tmp_path, {"tests/test_ok.py": "def test_ok() -> None:\n    assert True\n"})

    assert check_test_integrity.main(["--base-ref", "--upload-pack=evil"], tmp_path) == 2
    assert capsys.readouterr().out.strip() != ""

    assert check_test_integrity.main(["--base-ref", "nonexistent-ref-xyz"], tmp_path) == 2
    assert capsys.readouterr().out.strip() != ""

    assert clean_file.read_bytes() == original_bytes


def test_base_ref_detects_removed_test_file_and_net_test_drop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(
        tmp_path,
        {
            "tests/test_a.py": (
                "def test_one() -> None:\n"
                "    assert True\n\n"
                "async def test_two() -> None:\n"
                "    assert True\n"
            ),
            "tests/test_b.py": "def test_three() -> None:\n    assert True\n",
        },
    )

    (tmp_path / "tests" / "test_b.py").unlink()
    _write(tmp_path / "tests" / "test_a.py", "def test_one() -> None:\n    assert True\n")

    code = check_test_integrity.main(["--base-ref", "HEAD"], tmp_path)
    out = capsys.readouterr().out

    assert code == 1
    assert "tests/test_b.py:1: [test-file-removed]" in out
    assert "[test-count-regression]" in out
    assert "2 -> 1 (-1)" in out
    assert "1 -> 0 (-1)" in out
    assert "total 3 -> 1 (-2)" in out


def test_base_ref_accepts_auditable_exception_and_rejects_short_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(
        tmp_path,
        {
            "tests/test_a.py": (
                "def test_one() -> None:\n"
                "    assert True\n\n"
                "def test_two() -> None:\n"
                "    assert True\n"
            ),
            "tests/test_b.py": "def test_three() -> None:\n    assert True\n",
        },
    )

    # Short inline reason is rejected.
    _write(
        tmp_path / "tests" / "test_a.py",
        "# test-integrity: allow-reduction - short\ndef test_one() -> None:\n    assert True\n",
    )
    assert check_test_integrity.main(["--base-ref", "HEAD"], tmp_path) == 1
    capsys.readouterr()

    # Descriptive inline reason >= 10 chars is accepted when no file is removed.
    _write(
        tmp_path / "tests" / "test_a.py",
        "# test-integrity: allow-reduction - consolidated redundant unit checks\n"
        "def test_one() -> None:\n"
        "    assert True\n",
    )
    code_inline = check_test_integrity.main(["--base-ref", "HEAD"], tmp_path)
    out_inline = capsys.readouterr().out
    assert code_inline == 0
    assert "AUDIT EXCEPTION" in out_inline
    assert "TEST INTEGRITY PASSED" in out_inline

    # Removing a test file with short CLI reason is rejected; descriptive CLI reason passes.
    (tmp_path / "tests" / "test_b.py").unlink()
    assert (
        check_test_integrity.main(
            ["--base-ref", "HEAD", "--allow-reduction-reason", "too short"], tmp_path
        )
        == 1
    )
    capsys.readouterr()

    code_cli = check_test_integrity.main(
        [
            "--base-ref",
            "HEAD",
            "--allow-reduction-reason",
            "Removed deprecated module suite after ADR approval",
        ],
        tmp_path,
    )
    out_cli = capsys.readouterr().out
    assert code_cli == 0
    assert "AUDIT EXCEPTION" in out_cli
    assert "TEST INTEGRITY PASSED" in out_cli


def test_tests_as_data_blocks_unauthorized_fixture_changes_and_allows_audited(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(
        tmp_path,
        {
            "harness.toml": '[test_integrity]\nprotected_fixtures = ["tests/golden/**"]\n',
            "tests/test_sample.py": "def test_sample() -> None:\n    assert True\n",
            "tests/golden/modify.json": '{"v": 1}\n',
            "tests/golden/remove.json": '{"v": 2}\n',
        },
    )

    _write(tmp_path / "tests" / "golden" / "modify.json", '{"v": 99}\n')
    _write(tmp_path / "tests" / "golden" / "added.json", '{"v": 3}\n')
    (tmp_path / "tests" / "golden" / "remove.json").unlink()

    code = check_test_integrity.main(["--base-ref", "HEAD"], tmp_path)
    out = capsys.readouterr().out
    assert code == 1
    assert "tests/golden/modify.json:1: [tests-as-data-modified]" in out
    assert "tests/golden/added.json:1: [tests-as-data-modified]" in out
    assert "tests/golden/remove.json:1: [tests-as-data-modified]" in out

    # Short reason is rejected.
    assert (
        check_test_integrity.main(
            ["--base-ref", "HEAD", "--allow-fixture-change-reason", "short"], tmp_path
        )
        == 1
    )
    capsys.readouterr()

    # Valid reason >= 10 chars passes and logs AUDIT EXCEPTION.
    code_ok = check_test_integrity.main(
        [
            "--base-ref",
            "HEAD",
            "--allow-fixture-change-reason",
            "Updated golden snapshots for schema v2",
        ],
        tmp_path,
    )
    out_ok = capsys.readouterr().out
    assert code_ok == 0
    assert "AUDIT EXCEPTION" in out_ok
    assert "TEST INTEGRITY PASSED" in out_ok

    # Also verify CLI --protected-fixtures flag works without harness.toml entry.
    _write(tmp_path / "harness.toml", '[project]\nname = "demo"\n')
    code_cli = check_test_integrity.main(
        ["--base-ref", "HEAD", "--protected-fixtures", "tests/golden/**"],
        tmp_path,
    )
    assert code_cli == 1


def test_tests_as_data_is_strictly_opt_in_when_unconfigured(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(
        tmp_path,
        {
            "tests/test_sample.py": "def test_sample() -> None:\n    assert True\n",
            "tests/fixtures/data.json": '{"ok": true}\n',
        },
    )

    _write(tmp_path / "tests" / "fixtures" / "data.json", '{"ok": false}\n')
    _write(tmp_path / "tests" / "fixtures" / "extra.json", '{"extra": 1}\n')

    code = check_test_integrity.main(["--base-ref", "HEAD"], tmp_path)
    out = capsys.readouterr().out

    assert code == 0
    assert "TEST INTEGRITY PASSED" in out


def test_gate_registered_in_python_pack_and_harness_toml() -> None:
    pack = config.load_pack(REPO_ROOT, "python")
    py_gate = next((g for g in pack.gates if g.name == "py-test-integrity"), None)
    assert py_gate is not None
    assert py_gate.command == ("python", "harness/packs/python/scripts/check_test_integrity.py")
    assert py_gate.group == "stack"
    assert py_gate.fast is True
    assert py_gate.timeout <= 120
    assert py_gate.requires_glob == "**/*.py"

    harness_cfg = config.load(REPO_ROOT / "harness.toml")
    harness_gate = next((g for g in harness_cfg.gates if g.name == "test-integrity"), None)
    assert harness_gate is not None
    assert harness_gate.command == (
        "python",
        "harness/packs/python/scripts/check_test_integrity.py",
    )
    assert harness_gate.group == "harness"
    assert harness_gate.fast is True
    assert harness_gate.timeout <= 120


def test_chained_and_unanchored_noqa_and_type_ignore_bypass_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bypass_source = "\n".join(
        [
            "def test_bypasses() -> None:",
            "    a = 1  # noqa: E501  # noqa: F401",
            "    b = 2  # type: ignore[arg-type]  # noqa: E501",
            "    c = 3  # a  # noqa: F401",
            (
                "    d = 4  # type: ignore[arg-type]  # noqa: E501"
                " - explicit descriptive rationale here"
            ),
            "    assert (a, b, c, d)",
            "",
        ]
    )
    _write(tmp_path / "tests" / "test_bypass.py", bypass_source)

    code = check_test_integrity.main([], tmp_path)
    out = capsys.readouterr().out

    assert code == 1, out
    assert "tests/test_bypass.py:2: [unjustified-noqa]" in out, out
    assert "tests/test_bypass.py:3: [unjustified-noqa]" in out, out
    assert "tests/test_bypass.py:3: [unjustified-type-ignore]" in out, out
    assert "tests/test_bypass.py:4: [unjustified-noqa]" in out, out
    assert "tests/test_bypass.py:5:" not in out, out


def test_base_ref_resolves_sha_and_separates_paths_in_git_diff(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_git_repo(
        tmp_path,
        {
            "tests/test_ok.py": "def test_ok() -> None:\n    assert True\n",
            "v1": "file sharing name with git tag\n",
        },
    )
    _git(tmp_path, "tag", "v1")

    code = check_test_integrity.main(["--base-ref", "v1"], tmp_path)
    out = capsys.readouterr().out

    assert code == 0, out
    assert "TEST INTEGRITY PASSED" in out
