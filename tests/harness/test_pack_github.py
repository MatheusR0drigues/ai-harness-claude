"""Tests for the github pack static workflow lint gate (check_github_workflows.py)."""

from __future__ import annotations

import ast
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, cast

import config
import pytest
import verify

SCRIPT_PATH = (
    config.REPO_ROOT / "harness" / "packs" / "github" / "scripts" / "check_github_workflows.py"
)
SHA40 = "3d3c42e5aac5ba805825da76410c181273ba90b1"
SHA40_ALT = "c18668ad3cf93ea998bef934396af7bb5c839dc7"
DOCKER_SHA256 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


class _ViolationProto(Protocol):
    rel: str
    line: int
    rule: str
    message: str
    severity: str

    def format(self) -> str: ...


class _WorkflowLintModule(Protocol):
    Violation: Callable[..., _ViolationProto]

    def lint_workflow_text(
        self,
        text: str,
        rel: str,
        *,
        strict_finops: bool = False,
    ) -> list[_ViolationProto]: ...

    def main(self, argv: Sequence[str] | None = None) -> int: ...


def _load_module() -> _WorkflowLintModule:
    assert SCRIPT_PATH.is_file(), f"missing script: {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("check_github_workflows", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_github_workflows"] = module
    spec.loader.exec_module(module)
    return cast(_WorkflowLintModule, module)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_github_pack_registers_workflows_lint() -> None:
    pack = config.load_pack(config.REPO_ROOT, "github")
    gates = {gate.name: gate for gate in pack.gates}

    assert "github-workflows-lint" in gates
    gate = gates["github-workflows-lint"]
    assert gate.group == "stack"
    assert gate.fast is True
    assert gate.timeout == 120
    assert gate.requires_glob == ".github/workflows/*.y*ml"
    assert gate.command == (
        "python",
        "harness/packs/github/scripts/check_github_workflows.py",
    )


def test_workflows_lint_valid_yml_and_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_module()
    write(
        tmp_path / ".github" / "workflows" / "ci.yml",
        f"""\
name: ci
on: [push]
permissions: read-all

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40} # v7.0.1
        with:
          persist-credentials: false
      - uses: ./local/actions/setup
      - uses: docker://ghcr.io/org/app@sha256:{DOCKER_SHA256}
""",
    )
    write(
        tmp_path / ".github" / "workflows" / "deploy.yaml",
        f"""\
name: deploy
on: [workflow_dispatch]

jobs:
  reusable:
    permissions: {{ contents: read }}
    uses: org/repo/.github/workflows/release.yml@{SHA40_ALT}
""",
    )
    monkeypatch.chdir(tmp_path)

    code = mod.main([])
    out = capsys.readouterr().out

    assert code == 0, out
    assert "PASSED" in out


@pytest.mark.parametrize(
    ("workflow_text", "expected_code", "expected_rule"),
    [
        pytest.param(
            f"""\
name: short-sha
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@a1b2c3d
""",
            1,
            "unpinned-action",
            id="short_sha",
        ),
        pytest.param(
            """\
name: mutable-tag-v4
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v4
""",
            1,
            "unpinned-action",
            id="mutable_tag_v4",
        ),
        pytest.param(
            """\
name: mutable-tag-main
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: org/custom-action@main
""",
            1,
            "unpinned-action",
            id="mutable_tag_main",
        ),
        pytest.param(
            f"""\
name: write-all-top
on: [push]
permissions: write-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            "permissions-write-all",
            id="write_all_top",
        ),
        pytest.param(
            f"""\
name: write-all-job
on: [push]
jobs:
  build:
    permissions: write-all
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            "permissions-write-all",
            id="write_all_job",
        ),
        pytest.param(
            f"""\
name: missing-perms
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            "missing-permissions",
            id="missing_permissions_everywhere",
        ),
        pytest.param(
            f"""\
name: partial-perms
on: [push]
jobs:
  lint:
    permissions: read-all
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            "missing-permissions",
            id="missing_permissions_one_of_two_jobs",
        ),
        pytest.param(
            f"""\
name: checkout-no-persist
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout
        uses: actions/checkout@{SHA40}
        with:
          fetch-depth: 0
""",
            1,
            "checkout-persist-credentials",
            id="checkout_without_persist_credentials_false",
        ),
        pytest.param(
            f"""\
name: checkout-persist-true
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: true
""",
            1,
            "checkout-persist-credentials",
            id="checkout_with_persist_credentials_true",
        ),
        pytest.param(
            f"""\
name: tab-indent
on: [push]
permissions: read-all
jobs:
\tbuild:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            "no-tab",
            id="tab_indentation",
        ),
        pytest.param(
            """\
name: block-scalar-run
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: |
          # uses: actions/checkout@v4
          echo "permissions: write-all"
          \techo "tab inside script body"
        if: always()
""",
            0,
            "",
            id="block_scalar_ignores_uses_and_permissions_and_tab",
        ),
        pytest.param(
            """\
name: allow-inline
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5 # workflow-lint: allow unpinned-action - internal mirror
""",
            0,
            "",
            id="allow_inline_with_reason",
        ),
        pytest.param(
            f"""\
name: allow-previous-line
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      # workflow-lint: allow checkout-persist-credentials - push tag needs GITHUB_TOKEN
      - uses: actions/checkout@{SHA40}
""",
            0,
            "",
            id="allow_previous_line_with_reason",
        ),
        pytest.param(
            """\
name: allow-without-reason
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5 # workflow-lint: allow unpinned-action
""",
            1,
            "unpinned-action",
            id="allow_without_reason_still_fails",
        ),
    ],
)
def test_workflows_lint_rules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    expected_code: int,
    expected_rule: str,
) -> None:
    mod = _load_module()
    write(tmp_path / ".github" / "workflows" / "test.yml", workflow_text)
    monkeypatch.chdir(tmp_path)

    code = mod.main([])
    out = capsys.readouterr().out

    assert code == expected_code, out
    if expected_rule:
        assert f"[{expected_rule}]" in out
        assert ".github/workflows/test.yml:" in out


def test_workflows_lint_skips_when_no_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_module()
    write(tmp_path / "README.md", "# empty repo\n")
    monkeypatch.chdir(tmp_path)

    assert mod.main([]) == 0

    pack = config.load_pack(config.REPO_ROOT, "github")
    gate = next(g for g in pack.gates if g.name == "github-workflows-lint")
    ran: list[str] = []

    def fake_runner(cmd: Sequence[str], _timeout: int) -> verify.RunResult:
        ran.append(" ".join(cmd))
        return verify.RunResult(0, "")

    ok, report = verify.run_gates((gate,), fake_runner, root=tmp_path)

    assert ok
    assert ran == []
    assert "SKIPPED: github-workflows-lint" in report


def test_workflows_lint_unreadable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_module()
    bad_file = tmp_path / ".github" / "workflows" / "broken.yml"
    bad_file.parent.mkdir(parents=True, exist_ok=True)
    bad_file.write_bytes(b"\x80\x81\xffinvalid-utf8")
    monkeypatch.chdir(tmp_path)

    assert mod.main([]) == 2
    assert "broken.yml" in capsys.readouterr().out
    assert mod.main(["does/not/exist.yml"]) == 2


@pytest.mark.parametrize(
    ("workflow_text", "expected_code", "expected_rules"),
    [
        pytest.param(
            f"""\
name: checkout-mixed-case
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: Actions/Checkout@{SHA40}
""",
            1,
            ("checkout-persist-credentials",),
            id="checkout_case_insensitive_missing_persist",
        ),
        pytest.param(
            f"""\
name: checkout-upper-case-ok
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: ACTIONS/CHECKOUT@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            (),
            id="checkout_case_insensitive_with_persist_false",
        ),
        pytest.param(
            f"""\
name: flow-persist-prefix-hyphen
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ foo-persist-credentials: false }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_prefix_hyphen_rejected",
        ),
        pytest.param(
            f"""\
name: flow-persist-prefix-underscore
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ foo_persist-credentials: false }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_prefix_underscore_rejected",
        ),
        pytest.param(
            f"""\
name: flow-persist-double-quoted
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ "persist-credentials": false }}
""",
            0,
            (),
            id="flow_persist_double_quoted_key_allowed",
        ),
        pytest.param(
            f"""\
name: flow-persist-single-quoted
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ 'persist-credentials': false }}
""",
            0,
            (),
            id="flow_persist_single_quoted_key_allowed",
        ),
        pytest.param(
            """\
name: flow-step-unpinned-checkout
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - { uses: actions/checkout@v4 }
""",
            1,
            ("unpinned-action", "checkout-persist-credentials"),
            id="flow_step_unpinned_checkout_reports_both",
        ),
        pytest.param(
            f"""\
name: flow-step-pinned-no-persist
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {{ uses: actions/checkout@{SHA40} }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_step_pinned_checkout_missing_persist",
        ),
        pytest.param(
            f"""\
name: flow-step-pinned-persist-false
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {{ uses: actions/checkout@{SHA40}, with: {{ persist-credentials: false }} }}
""",
            0,
            (),
            id="flow_step_pinned_checkout_with_persist_false",
        ),
        pytest.param(
            f"""\
name: flow-step-pinned-quoted-persist-false
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {{ uses: actions/checkout@{SHA40}, with: {{ "persist-credentials": false }} }}
""",
            0,
            (),
            id="flow_step_pinned_checkout_with_quoted_persist_false",
        ),
        pytest.param(
            f"""\
name: flow-step-pinned-spoofed-persist
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {{ uses: actions/checkout@{SHA40}, with: {{ foo-persist-credentials: false }} }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_step_pinned_checkout_spoofed_persist",
        ),
        pytest.param(
            f"""\
name: flow-step-multiline-ok
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {{
          uses: actions/checkout@{SHA40},
          with: {{
            persist-credentials: false
          }}
        }}
""",
            0,
            (),
            id="flow_step_multiline_valid",
        ),
        pytest.param(
            """\
name: flow-step-multiline-unpinned
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {
          uses: actions/checkout@v4
        }
""",
            1,
            ("unpinned-action", "checkout-persist-credentials"),
            id="flow_step_multiline_unpinned_reports_both",
        ),
        pytest.param(
            f"""\
name: perms-write-all-upper
on: [push]
permissions: WRITE-ALL
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_write_all_uppercase",
        ),
        pytest.param(
            f"""\
name: perms-write-all-anchor
on: [push]
permissions: &p write-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_write_all_with_anchor",
        ),
        pytest.param(
            f"""\
name: perms-write-all-tag
on: [push]
permissions: !!str write-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_write_all_with_tag",
        ),
        pytest.param(
            f"""\
name: perms-write-all-quoted-space
on: [push]
permissions: "write-all "
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_write_all_quoted_trailing_space",
        ),
        pytest.param(
            f"""\
name: perms-empty-top-comment
on: [push]
permissions:
  # none
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("missing-permissions",),
            id="permissions_empty_top_comment_only",
        ),
        pytest.param(
            f"""\
name: perms-empty-job-comment
on: [push]
jobs:
  build:
    permissions:
      # none
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("missing-permissions",),
            id="permissions_empty_job_comment_only",
        ),
        pytest.param(
            f"""\
name: perms-empty-flow-object
on: [push]
permissions: {{}}
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            0,
            (),
            id="permissions_empty_flow_object_is_valid",
        ),
        pytest.param(
            f"""\
name: tab-after-dash
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      -\tuses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            ("no-tab",),
            id="tab_after_dash_detected",
        ),
        pytest.param(
            """\
name: tab-after-dash-unpinned
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      -\tuses: astral-sh/setup-uv@v4
""",
            1,
            ("no-tab", "unpinned-action"),
            id="tab_after_dash_still_checks_uses",
        ),
        pytest.param(
            """\
name: allow-too-short-reason
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5 # workflow-lint: allow unpinned-action - ok
""",
            1,
            ("unpinned-action",),
            id="allow_reason_too_short_rejected",
        ),
        pytest.param(
            """\
name: allow-single-char-reason
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5 # workflow-lint: allow unpinned-action - x
""",
            1,
            ("unpinned-action",),
            id="allow_reason_single_char_rejected",
        ),
        pytest.param(
            f"""\
name: flow-persist-in-note-trailing-space
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ note: "persist-credentials: false " }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_spoofed_in_note_trailing_space",
        ),
        pytest.param(
            f"""\
name: flow-persist-in-note-suffix
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ note: "persist-credentials: false foo" }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_spoofed_in_note_suffix",
        ),
        pytest.param(
            f"""\
name: flow-persist-in-note-comma
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ note: "persist-credentials: false, ok" }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_spoofed_in_note_comma",
        ),
        pytest.param(
            f"""\
name: flow-persist-duplicate-last-true
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ persist-credentials: false, persist-credentials: true }}
""",
            1,
            ("checkout-persist-credentials",),
            id="flow_persist_duplicate_last_key_wins_true",
        ),
        pytest.param(
            f"""\
name: flow-persist-duplicate-last-false
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ persist-credentials: true, persist-credentials: false }}
""",
            0,
            (),
            id="flow_persist_duplicate_last_key_wins_false",
        ),
        pytest.param(
            f"""\
name: flow-persist-bool-tag
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ persist-credentials: !bool false }}
""",
            0,
            (),
            id="flow_persist_bool_tag_false_allowed",
        ),
        pytest.param(
            f"""\
name: flow-persist-quoted-no-space
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40}
        with: {{ "persist-credentials":false }}
""",
            0,
            (),
            id="flow_persist_quoted_key_no_space_allowed",
        ),
        pytest.param(
            f"""\
name: perms-job-multiline-write-all
on: [push]
permissions: read-all
jobs:
  b:
    permissions:
      write-all
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_job_multiline_scalar_write_all",
        ),
        pytest.param(
            f"""\
name: perms-top-anchor-multiline-write-all
on: [push]
permissions: &p
  write-all
jobs:
  b:
    permissions: read-all
    runs-on: ubuntu-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
""",
            1,
            ("permissions-write-all",),
            id="permissions_top_anchor_multiline_scalar_write_all",
        ),
        pytest.param(
            """\
name: flow-step-quoted-uses-no-space
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - {"uses":"actions/checkout@v4"}
""",
            1,
            ("unpinned-action", "checkout-persist-credentials"),
            id="flow_step_quoted_key_no_space_reports_both",
        ),
    ],
)
def test_workflows_lint_audit_regressions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    expected_code: int,
    expected_rules: tuple[str, ...],
) -> None:
    mod = _load_module()
    write(tmp_path / ".github" / "workflows" / "test.yml", workflow_text)
    monkeypatch.chdir(tmp_path)

    code = mod.main([])
    out = capsys.readouterr().out

    assert code == expected_code, out
    for rule in expected_rules:
        assert f"[{rule}]" in out, out
        assert ".github/workflows/test.yml:" in out


def test_pack_github_stdlib_only() -> None:
    tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".", 1)[0])

    assert "yaml" not in imported
    non_stdlib = sorted(name for name in imported if name not in sys.stdlib_module_names)
    assert non_stdlib == []


def test_violation_format_error_and_warning() -> None:
    mod = _load_module()
    err = mod.Violation("ci.yml", 12, "FINOPS-001", "duplicate trigger", "error")
    default_err = mod.Violation("ci.yml", 12, "FINOPS-001", "duplicate trigger")
    warn = mod.Violation("ci.yml", 15, "FINOPS-008", "mutable runner", "warning")

    assert err.format() == "ci.yml:12: [FINOPS-001] duplicate trigger"
    assert default_err.format() == "ci.yml:12: [FINOPS-001] duplicate trigger"
    assert warn.format() == "ci.yml:15: [warning] [FINOPS-008] mutable runner"


def test_finops_strict_mode_and_allow_case_insensitive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_module()
    warn_only = tmp_path / ".github" / "workflows" / "warn.yml"
    write(
        warn_only,
        f"""\
name: warn-only
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
    )
    monkeypatch.chdir(tmp_path)

    assert mod.main([]) == 0
    warn_out = capsys.readouterr().out
    assert "[warning] [FINOPS-008]" in warn_out

    assert mod.main(["--strict-finops"]) == 1
    strict_out = capsys.readouterr().out
    assert "[FINOPS-008]" in strict_out

    allow_upper = f"""\
name: allow-upper
on: [push]
permissions: read-all
jobs:
  build:
    # workflow-lint: allow FINOPS-008 - legacy runner required
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
"""
    assert mod.lint_workflow_text(allow_upper, ".github/workflows/a.yml") == []

    allow_lower = f"""\
name: allow-lower
on: [push]
permissions: read-all
jobs:
  build:
    # workflow-lint: allow finops-008 - legacy runner required
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
"""
    assert mod.lint_workflow_text(allow_lower, ".github/workflows/b.yml") == []

    allow_short = f"""\
name: allow-short
on: [push]
permissions: read-all
jobs:
  build:
    # workflow-lint: allow finops-008 - no
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
"""
    short_violations = mod.lint_workflow_text(allow_short, ".github/workflows/c.yml")
    assert [v.rule for v in short_violations] == ["FINOPS-008"]


def test_finops_error_always_fails_even_without_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_module()
    write(
        tmp_path / ".github" / "workflows" / "err.yml",
        f"""\
name: err-always
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: windows-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
    )
    monkeypatch.chdir(tmp_path)

    assert mod.main([]) == 1
    assert mod.main(["--strict-finops"]) == 1


def _run_lint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    filename: str,
    text: str,
    *,
    strict: bool = False,
) -> tuple[int, str]:
    mod = _load_module()
    write(tmp_path / ".github" / "workflows" / filename, text)
    monkeypatch.chdir(tmp_path)
    argv = ["--strict-finops"] if strict else []
    code = mod.main(argv)
    return code, capsys.readouterr().out


@pytest.mark.parametrize(
    ("workflow_text", "expected_code", "expect_rule"),
    [
        pytest.param(
            f"""\
name: dup-flow-list
on: [push, pull_request]
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_flow_list_error",
        ),
        pytest.param(
            f"""\
name: dup-quoted-on
"on": [push, pull_request]
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_quoted_on_error",
        ),
        pytest.param(
            f"""\
name: dup-feat-branch
on:
  push:
    branches: [main, "feat/*"]
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_feat_branch_error",
        ),
        pytest.param(
            f"""\
name: dup-wildcard-branch
on:
  push:
    branches: ["*"]
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_wildcard_branch_error",
        ),
        pytest.param(
            f"""\
name: dup-branches-ignore
on:
  push:
    branches-ignore: [docs]
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_branches_ignore_without_branches_error",
        ),
        pytest.param(
            f"""\
name: push-main-only
on:
  push:
    branches: [main]
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_001_protected_main_clean",
        ),
        pytest.param(
            f"""\
name: push-protected-set
on:
  push:
    branches:
      - master
      - "release/*"
      - "release/**"
      - "hotfix/*"
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_001_protected_branches_clean",
        ),
        pytest.param(
            f"""\
name: push-tags
on:
  push:
    tags: ["v*"]
  pull_request:
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_001_push_tags_clean",
        ),
        pytest.param(
            f"""\
name: dup-block-seq-indented
on:
  - push
  - pull_request
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_block_seq_indented_error",
        ),
        pytest.param(
            f"""\
name: dup-block-seq-flush
on:
- push
- pull_request
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_001_block_seq_flush_error",
        ),
        pytest.param(
            f"""\
name: dup-allowed
# workflow-lint: allow finops-001 - intentional dual branch check
on: [push, pull_request]
concurrency:
  group: ci-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_001_allow_clean",
        ),
    ],
)
def test_finops_001_duplicate_triggers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    expected_code: int,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=True)
    assert code == expected_code, out
    assert ("[FINOPS-001]" in out) is expect_rule, out


@pytest.mark.parametrize(
    ("workflow_text", "strict", "expected_code", "expected_severity", "expect_rule"),
    [
        pytest.param(
            f"""\
name: pr-no-concurrency
on: [pull_request]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_pr_only_error",
        ),
        pytest.param(
            f"""\
name: mixed-no-concurrency
on:
  push:
    branches: [main]
  pull_request:
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            0,
            "warning",
            True,
            id="finops_002_mixed_warning_default",
        ),
        pytest.param(
            f"""\
name: mixed-no-concurrency-strict
on:
  push:
    branches: [main]
  pull_request:
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            1,
            "warning",
            True,
            id="finops_002_mixed_strict_fails",
        ),
        pytest.param(
            f"""\
name: pr-cancel-true
on: pull_request
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_cancel_true_clean",
        ),
        pytest.param(
            f"""\
name: pr-cancel-expr
on: [pull_request]
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: ${{{{ github.ref != 'refs/heads/main' }}}}
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_cancel_expr_clean",
        ),
        pytest.param(
            f"""\
name: pr-cancel-false
on: [pull_request]
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: false
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_cancel_false_error",
        ),
        pytest.param(
            f"""\
name: pr-cancel-expr-false-nospace
on: [pull_request]
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: ${{{{false}}}}
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_cancel_expr_false_nospace_error",
        ),
        pytest.param(
            f"""\
name: pr-cancel-expr-false-multispace
on: [pull_request]
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: ${{{{  false  }}}}
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_cancel_expr_false_multispace_error",
        ),
        pytest.param(
            f"""\
name: pr-block-seq-indented
on:
  - pull_request
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_block_seq_indented_error",
        ),
        pytest.param(
            f"""\
name: pr-block-seq-flush
on:
- pull_request
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            1,
            "error",
            True,
            id="finops_002_block_seq_flush_error",
        ),
        pytest.param(
            f"""\
name: pr-job-level-concurrency
on: [pull_request]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    concurrency:
      group: a-${{{{ github.ref }}}}
      cancel-in-progress: true
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    concurrency: {{ group: b-${{{{ github.ref }}}}, cancel-in-progress: true }}
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_all_jobs_cancellable_clean",
        ),
        pytest.param(
            f"""\
name: pr-with-environment
on: [pull_request]
permissions: read-all
jobs:
  preview:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: staging
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_environment_exempt",
        ),
        pytest.param(
            f"""\
name: reusable-only
on: [workflow_call]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_workflow_call_only_exempt",
        ),
        pytest.param(
            f"""\
name: pr-allowed
# workflow-lint: allow FINOPS-002 - serial queue needed for state
on: [pull_request]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            True,
            0,
            "",
            False,
            id="finops_002_allow_clean",
        ),
    ],
)
def test_finops_002_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expected_severity: str,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-002]" in out) is expect_rule, out
    if expected_severity == "warning":
        assert "[warning] [FINOPS-002]" in out, out


@pytest.mark.parametrize(
    ("workflow_text", "strict", "expected_code", "expect_rule"),
    [
        pytest.param(
            f"""\
name: uv-cache-false
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: false
          prune-cache: true
""",
            True,
            1,
            True,
            id="finops_003_uv_enable_cache_false",
        ),
        pytest.param(
            f"""\
name: uv-missing-prune
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: true
""",
            False,
            0,
            True,
            id="finops_003_uv_missing_prune_cache_warning",
        ),
        pytest.param(
            f"""\
name: uv-prune-false
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: auto
          prune-cache: false
""",
            True,
            1,
            True,
            id="finops_003_uv_prune_cache_false",
        ),
        pytest.param(
            f"""\
name: uv-auto-prune
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: auto
          prune-cache: true
""",
            True,
            0,
            False,
            id="finops_003_uv_auto_prune_true_clean",
        ),
        pytest.param(
            f"""\
name: uv-true-prune
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: true
          prune-cache: true
""",
            True,
            0,
            False,
            id="finops_003_uv_true_prune_true_clean",
        ),
        pytest.param(
            f"""\
name: node-subdir-no-cache
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/setup-node@{SHA40}
        working-directory: frontend
""",
            True,
            1,
            True,
            id="finops_003_node_nonroot_without_cache",
        ),
        pytest.param(
            f"""\
name: node-defaults-subdir-no-dep-path
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    defaults:
      run:
        working-directory: apps/web
    steps:
      - uses: actions/setup-node@{SHA40}
        with:
          cache: npm
""",
            True,
            1,
            True,
            id="finops_003_node_nonroot_missing_dep_path",
        ),
        pytest.param(
            f"""\
name: node-root-no-cache
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/setup-node@{SHA40}
""",
            True,
            0,
            False,
            id="finops_003_node_root_without_cache_clean",
        ),
        pytest.param(
            f"""\
name: node-oidc-publish-exempt
on: [push]
permissions:
  contents: read
  id-token: write
jobs:
  publish:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/setup-node@{SHA40}
        working-directory: packages/sdk
        with:
          package-manager-cache: false
      - run: npm publish --provenance
""",
            True,
            0,
            False,
            id="finops_003_node_oidc_publish_exempt",
        ),
        pytest.param(
            f"""\
name: node-oidc-publish-no-pkg-cache-exempt
on: [push]
permissions:
  contents: read
  id-token: write
jobs:
  publish:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/setup-node@{SHA40}
        working-directory: web
      - run: npm publish --provenance
""",
            True,
            0,
            False,
            id="finops_003_node_oidc_publish_without_pkg_cache_flag_exempt",
        ),
        pytest.param(
            f"""\
name: node-pkg-cache-false-no-oidc-exempt
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/setup-node@{SHA40}
        working-directory: web
        with:
          package-manager-cache: false
""",
            True,
            0,
            False,
            id="finops_003_node_pkg_cache_false_without_oidc_exempt",
        ),
        pytest.param(
            f"""\
name: uv-oidc-publish-exempt
on: [push]
permissions: read-all
jobs:
  publish:
    permissions:
      contents: read
      id-token: write
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: false
      - run: uv publish
""",
            True,
            0,
            False,
            id="finops_003_uv_oidc_publish_exempt",
        ),
        pytest.param(
            f"""\
name: uv-cache-allowed
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      # workflow-lint: allow FINOPS-003 - clean room build requires no cache
      - uses: astral-sh/setup-uv@{SHA40_ALT}
        with:
          enable-cache: false
""",
            True,
            0,
            False,
            id="finops_003_allow_clean",
        ),
    ],
)
def test_finops_003_cache_hygiene(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-003]" in out) is expect_rule, out


@pytest.mark.parametrize(
    ("filename", "workflow_text", "expected_code", "expect_rule"),
    [
        pytest.param(
            "deploy.yml",
            f"""\
name: app
on: [push]
permissions: read-all
jobs:
  ship:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_004_deploy_filename_on_push_error",
        ),
        pytest.param(
            "ship.yml",
            f"""\
name: release-pipeline
on: [push]
permissions: read-all
jobs:
  cloudrun:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_004_name_and_job_cloudrun_error",
        ),
        pytest.param(
            "infra.yml",
            f"""\
name: infra
on: [push]
permissions: read-all
jobs:
  firebase:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
  terraform-apply:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_004_firebase_and_terraform_apply_error",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on:
  push:
    paths: ["app/**"]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_push_paths_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on:
  push:
    paths-ignore: ["docs/**"]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_push_paths_ignore_clean",
        ),
        pytest.param(
            "release.yml",
            f"""\
name: release
on:
  push:
    tags: ["v*"]
permissions: read-all
jobs:
  release:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_push_tags_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on: [workflow_dispatch, release, workflow_call, workflow_run]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_non_push_triggers_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - id: changes
        run: echo "changed=true"
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_step_id_changes_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - id: filter
        uses: dorny/paths-filter@{SHA40}
""",
            0,
            False,
            id="finops_004_paths_filter_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: |
          git diff --name-only HEAD^1 HEAD
""",
            0,
            False,
            id="finops_004_git_diff_in_run_block_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on:
  - push
permissions: read-all
jobs:
  ship:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_004_block_seq_indented_push_error",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on:
- push
permissions: read-all
jobs:
  ship:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            1,
            True,
            id="finops_004_block_seq_flush_push_error",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - id: detect
        run: git -c core.quotePath=false diff --no-renames -z --name-only HEAD^1 HEAD
""",
            0,
            False,
            id="finops_004_git_c_quotePath_diff_clean",
        ),
        pytest.param(
            "deploy.yml",
            f"""\
name: deploy
# workflow-lint: allow FINOPS-004 - intentional full sync on push
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            False,
            id="finops_004_allow_clean",
        ),
    ],
)
def test_finops_004_unfiltered_deploy_push(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    filename: str,
    workflow_text: str,
    expected_code: int,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, filename, workflow_text, strict=True)
    assert code == expected_code, out
    assert ("[FINOPS-004]" in out) is expect_rule, out


@pytest.mark.parametrize(
    ("workflow_text", "strict", "expected_code", "expect_rule"),
    [
        pytest.param(
            f"""\
name: micro-jobs
on: [push]
permissions: read-all
jobs:
  lint:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
  typecheck:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
  unit:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            False,
            0,
            True,
            id="finops_005_three_micro_jobs_warning",
        ),
        pytest.param(
            """\
name: micro-jobs-fanout
on: [push]
permissions: read-all
jobs:
  detect:
    runs-on: ubuntu-slim
    steps:
      - run: echo "ok"
  lint:
    needs: detect
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "lint"
  typecheck:
    needs: [detect]
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "typecheck"
  unit:
    needs:
      - detect
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "unit"
""",
            True,
            1,
            True,
            id="finops_005_fanout_needs_detect_still_warns",
        ),
        pytest.param(
            """\
name: micro-slim-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-slim
    steps:
      - run: echo "a"
  b:
    runs-on: ubuntu-slim
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-slim
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_ubuntu_slim_exempt",
        ),
        pytest.param(
            """\
name: micro-matrix-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    strategy:
      matrix:
        py: ["3.11", "3.12"]
    steps:
      - run: echo "a"
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_matrix_exempt",
        ),
        pytest.param(
            """\
name: micro-services-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    services:
      db:
        image: postgres:17
    steps:
      - run: echo "a"
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_services_exempt",
        ),
        pytest.param(
            """\
name: micro-env-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: prod
    steps:
      - run: echo "a"
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_environment_exempt",
        ),
        pytest.param(
            """\
name: micro-distinct-perms-exempt
on: [push]
jobs:
  a:
    permissions:
      contents: read
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "a"
  b:
    permissions:
      contents: read
      id-token: write
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    permissions:
      contents: read
      packages: write
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_distinct_permissions_exempt",
        ),
        pytest.param(
            """\
name: micro-more-than-4-steps-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo 1
      - run: echo 2
      - run: echo 3
      - run: echo 4
      - run: echo 5
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_over_four_steps_exempt",
        ),
        pytest.param(
            """\
name: micro-chained-needs-exempt
on: [push]
permissions: read-all
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "a"
  b:
    needs: a
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    needs: b
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_chained_needs_exempt",
        ),
        pytest.param(
            f"""\
name: micro-reusable-exempt
on: [push]
permissions: read-all
jobs:
  a:
    uses: org/repo/.github/workflows/a.yml@{SHA40}
  b:
    uses: org/repo/.github/workflows/b.yml@{SHA40}
  c:
    uses: org/repo/.github/workflows/c.yml@{SHA40}
""",
            True,
            0,
            False,
            id="finops_005_reusable_uses_exempt",
        ),
        pytest.param(
            """\
name: micro-jobs-allowed
on: [push]
permissions: read-all
# workflow-lint: allow FINOPS-005 - separate jobs for clear PR checks
jobs:
  a:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "a"
  b:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "b"
  c:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "c"
""",
            True,
            0,
            False,
            id="finops_005_allow_clean",
        ),
    ],
)
def test_finops_005_micro_jobs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-005]" in out) is expect_rule, out


@pytest.mark.parametrize(
    ("workflow_text", "strict", "expected_code", "expected_severity", "expect_rule"),
    [
        pytest.param(
            f"""\
name: artifact-no-retention
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          path: dist/
""",
            False,
            1,
            "error",
            True,
            id="finops_006_missing_retention_error",
        ),
        pytest.param(
            f"""\
name: artifact-pr-over-7
on: [pull_request]
concurrency:
  group: pr-${{{{ github.ref }}}}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          path: dist/
          retention-days: 14
""",
            False,
            1,
            "error",
            True,
            id="finops_006_pr_14_days_error",
        ),
        pytest.param(
            f"""\
name: artifact-invalid-retention
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          retention-days: invalid
""",
            False,
            1,
            "error",
            True,
            id="finops_006_invalid_retention_error",
        ),
        pytest.param(
            f"""\
name: artifact-dynamic-retention
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          retention-days: ${{{{ inputs.days }}}}
""",
            True,
            0,
            "",
            False,
            id="finops_006_dynamic_retention_clean",
        ),
        pytest.param(
            f"""\
name: artifact-download-over-2
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: playwright-report
          retention-days: 3
  test:
    needs: build
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/download-artifact@{SHA40_ALT}
""",
            False,
            1,
            "error",
            True,
            id="finops_006_with_download_3_days_error",
        ),
        pytest.param(
            f"""\
name: artifact-download-2-days
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: playwright-report
          retention-days: 2
  test:
    needs: build
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/download-artifact@{SHA40_ALT}
""",
            True,
            0,
            "",
            False,
            id="finops_006_with_download_2_days_clean",
        ),
        pytest.param(
            f"""\
name: artifact-release-30-days
on:
  push:
    tags: ["v*"]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: bundle
          retention-days: 30
""",
            True,
            0,
            "",
            False,
            id="finops_006_release_tags_30_days_clean",
        ),
        pytest.param(
            f"""\
name: artifact-release-31-days
on:
  release:
    types: [published]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: bundle
          retention-days: 31
""",
            False,
            1,
            "error",
            True,
            id="finops_006_release_31_days_error",
        ),
        pytest.param(
            f"""\
name: artifact-diagnostic-without-failure
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: coverage-report
          path: traces/logs/screenshots/
          retention-days: 3
""",
            False,
            0,
            "warning",
            True,
            id="finops_006_diagnostic_without_failure_warning",
        ),
        pytest.param(
            f"""\
name: artifact-diagnostic-with-failure
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - if: failure()
        uses: actions/upload-artifact@{SHA40}
        with:
          name: playwright-trace
          path: report/screenshot/
          retention-days: 3
""",
            True,
            0,
            "",
            False,
            id="finops_006_diagnostic_with_failure_clean",
        ),
        pytest.param(
            f"""\
name: artifact-allowed
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      # workflow-lint: allow FINOPS-006 - compliance retention 14 days
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: audit-log
          retention-days: 14
""",
            True,
            0,
            "",
            False,
            id="finops_006_allow_clean",
        ),
    ],
)
def test_finops_006_upload_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expected_severity: str,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-006]" in out) is expect_rule, out
    if expected_severity == "warning":
        assert "[warning] [FINOPS-006]" in out, out


@pytest.mark.parametrize(
    ("cron_expr", "strict", "expected_code", "expect_rule", "with_allow"),
    [
        ("0 * * * *", False, 0, True, False),
        ("00 12 * * 1", True, 1, True, False),
        ("*/60 * * * *", True, 1, True, False),
        ("17 6 * * 1", True, 0, False, False),
        ("23 11 * * *", True, 0, False, False),
        ("41 3 * * 0", True, 0, False, False),
        ("0 * * * *", True, 0, False, True),
    ],
)
def test_finops_007_cron_top_of_hour(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    cron_expr: str,
    strict: bool,
    expected_code: int,
    expect_rule: bool,
    with_allow: bool,
) -> None:
    allow_comment = (
        "      # workflow-lint: allow FINOPS-007 - external market open window\n"
        if with_allow
        else ""
    )
    workflow_text = f"""\
name: nightly
on:
  schedule:
{allow_comment}    - cron: "{cron_expr}"
permissions: read-all
jobs:
  run:
    runs-on: ubuntu-slim
    steps:
      - run: echo "ok"
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-007]" in out) is expect_rule, out


@pytest.mark.parametrize(
    ("runner_expr", "strict", "expected_code", "expected_severity", "expect_rule", "with_allow"),
    [
        ("windows-2025", False, 1, "error", True, False),
        ("macos-15", False, 1, "error", True, False),
        ("windows-latest", False, 1, "error", True, False),
        ("macos-latest", False, 1, "error", True, False),
        ("ubuntu-latest", False, 0, "warning", True, False),
        ("ubuntu-latest", True, 1, "warning", True, False),
        ("ubuntu-24.04", True, 0, "", False, False),
        ("ubuntu-slim", True, 0, "", False, False),
        ("ubuntu-24.04-arm", True, 0, "", False, False),
        ("${{ matrix.os }}", True, 0, "", False, False),
        ("windows-2025", True, 0, "", False, True),
    ],
)
def test_finops_008_runner_sku(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runner_expr: str,
    strict: bool,
    expected_code: int,
    expected_severity: str,
    expect_rule: bool,
    with_allow: bool,
) -> None:
    allow_comment = (
        "    # workflow-lint: allow FINOPS-008 - native installer build\n" if with_allow else ""
    )
    workflow_text = f"""\
name: runner-check
on: [push]
permissions: read-all
jobs:
  build:
{allow_comment}    runs-on: {runner_expr}
    timeout-minutes: 10
    steps:
      - run: echo "ok"
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-008]" in out) is expect_rule, out
    if expected_severity == "warning":
        assert "[warning] [FINOPS-008]" in out, out


@pytest.mark.parametrize(
    ("workflow_text", "strict", "expected_code", "expected_severity", "expect_rule"),
    [
        pytest.param(
            """\
name: missing-timeout-default
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    steps:
      - run: echo "ok"
""",
            False,
            0,
            "warning",
            True,
            id="finops_009_default_warning",
        ),
        pytest.param(
            """\
name: missing-timeout-strict
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    steps:
      - run: echo "ok"
""",
            True,
            1,
            "error",
            True,
            id="finops_009_strict_error",
        ),
        pytest.param(
            """\
name: slim-no-timeout
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-slim
    steps:
      - run: echo "ok"
""",
            True,
            0,
            "",
            False,
            id="finops_009_ubuntu_slim_exempt",
        ),
        pytest.param(
            f"""\
name: reusable-caller
on: [push]
permissions: read-all
jobs:
  call:
    uses: org/repo/.github/workflows/sub.yml@{SHA40}
""",
            True,
            0,
            "",
            False,
            id="finops_009_reusable_caller_exempt",
        ),
        pytest.param(
            """\
name: explicit-timeout
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    steps:
      - run: echo "ok"
""",
            True,
            0,
            "",
            False,
            id="finops_009_with_timeout_clean",
        ),
        pytest.param(
            """\
name: timeout-allowed
on: [push]
permissions: read-all
jobs:
  # workflow-lint: allow FINOPS-009 - self-hosted bounded runner
  build:
    runs-on: ubuntu-24.04
    steps:
      - run: echo "ok"
""",
            True,
            0,
            "",
            False,
            id="finops_009_allow_clean",
        ),
    ],
)
def test_finops_009_timeout_minutes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expected_severity: str,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-009]" in out) is expect_rule, out
    if expected_severity == "warning":
        assert "[warning] [FINOPS-009]" in out, out
    elif expected_severity == "error":
        assert "[warning] [FINOPS-009]" not in out, out


@pytest.mark.parametrize(
    ("filename", "workflow_text", "strict", "expected_code", "expected_severity", "expect_rule"),
    [
        pytest.param(
            "ci.yml",
            """\
name: workflow
on:
  pull_request:
    paths: ["src/**"]
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            False,
            0,
            "warning",
            True,
            id="finops_010_ci_paths_warning",
        ),
        pytest.param(
            "gate.yml",
            """\
name: pr
on:
  pull_request:
    paths-ignore: ["docs/**"]
concurrency:
  group: gate-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            True,
            1,
            "error",
            True,
            id="finops_010_gate_paths_ignore_strict_error",
        ),
        pytest.param(
            "verify.yml",
            """\
name: Unit Test Suite
on:
  pull_request:
    paths: ["app/**"]
concurrency:
  group: test-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            True,
            1,
            "error",
            True,
            id="finops_010_name_test_strict_error",
        ),
        pytest.param(
            "lint.yml",
            """\
name: checks
on:
  pull_request:
    paths: ["**/*.py"]
concurrency:
  group: lint-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            True,
            1,
            "error",
            True,
            id="finops_010_lint_filename_strict_error",
        ),
        pytest.param(
            "docs.yml",
            """\
name: docs
on:
  pull_request:
    paths: ["docs/**"]
concurrency:
  group: docs-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            True,
            0,
            "",
            False,
            id="finops_010_non_ci_docs_clean",
        ),
        pytest.param(
            "ci.yml",
            """\
name: ci
# workflow-lint: allow FINOPS-010 - non-required advisory check
on:
  pull_request:
    paths: ["docs/**"]
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            True,
            0,
            "",
            False,
            id="finops_010_allow_clean",
        ),
    ],
)
def test_finops_010_pr_paths_on_ci(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    filename: str,
    workflow_text: str,
    strict: bool,
    expected_code: int,
    expected_severity: str,
    expect_rule: bool,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, filename, workflow_text, strict=strict)
    assert code == expected_code, out
    assert ("[FINOPS-010]" in out) is expect_rule, out
    if expected_severity == "warning":
        assert "[warning] [FINOPS-010]" in out, out
    elif expected_severity == "error":
        assert "[warning] [FINOPS-010]" not in out, out


@pytest.mark.parametrize("scalar_style", ["|", ">", "|-", ">-"])
def test_finops_block_scalars_do_not_trigger_false_positives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scalar_style: str,
) -> None:
    workflow_text = f"""\
name: block-scalar-safe
on:
  push:
    branches: [main]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: {scalar_style}
          on: [push, pull_request]
          cron: "0 * * * *"
          uses: actions/upload-artifact@v4
          runs-on: windows-latest
          permissions: write-all
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "ci.yml", workflow_text, strict=True)
    assert code == 0, out


def test_finops_step_nested_env_does_not_shadow_step_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_module()
    write(
        tmp_path / ".github" / "workflows" / "deploy.yml",
        f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Run step
        env:
          id: changes
        uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
    )
    write(
        tmp_path / ".github" / "workflows" / "diag.yml",
        f"""\
name: diag
on: [push]
permissions: read-all
jobs:
  test:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Upload trace
        env:
          if: failure()
        uses: actions/upload-artifact@{SHA40}
        with:
          name: playwright-trace
          retention-days: 3
""",
    )
    monkeypatch.chdir(tmp_path)

    code = mod.main([])
    out = capsys.readouterr().out
    assert code == 1, out
    assert "deploy.yml:" in out and "[FINOPS-004]" in out, out
    assert "diag.yml:" in out and "[warning] [FINOPS-006]" in out, out


def test_finops_sanitizes_and_truncates_echoed_scalars() -> None:
    mod = _load_module()
    long_val = "bad-" + ("x" * 130)
    ansi_ret = f'"\x1b[31m{long_val}\x1b[0m"'
    ansi_cron = f'"0 * * * * \x1b[31m{long_val}\x1b[0m"'
    ansi_runner = f'"windows-\x1b[31m{long_val}\x1b[0m"'

    wf_text = f"""\
name: sanitize-test
on:
  schedule:
    - cron: {ansi_cron}
permissions: read-all
jobs:
  build:
    runs-on: {ansi_runner}
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          retention-days: {ansi_ret}
"""
    violations = mod.lint_workflow_text(wf_text, ".github/workflows/sanitize.yml")
    by_rule = {v.rule: v for v in violations}

    assert {"FINOPS-006", "FINOPS-007", "FINOPS-008"} <= set(by_rule)
    for rule in ("FINOPS-006", "FINOPS-007", "FINOPS-008"):
        msg = by_rule[rule].message
        assert "\x1b" not in msg, f"{rule}: ESC leaked in {msg!r}"
        assert "..." in msg, f"{rule}: expected truncation in {msg!r}"
        assert len(msg) < 220, f"{rule}: message unexpectedly long ({len(msg)}): {msg!r}"


def test_finops_multiline_run_block_linear_git_diff_exempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    filler = "\n".join(f"          echo line-{idx}" for idx in range(300))
    workflow_text = f"""\
name: deploy
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: |
{filler}
          git -c core.quotePath=false diff --name-only HEAD^1 HEAD
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "deploy.yml", workflow_text, strict=True)
    assert code == 0, out


@pytest.mark.parametrize(
    ("workflow_text", "expected_code", "expected_rule"),
    [
        pytest.param(
            f"""\
name: step-env-block-tsv
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Export TSV
        env:
          TSV_DATA: |
            \tcol1\tcol2
        uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
""",
            0,
            "",
            id="step_env_block_scalar_tsv_no_tab",
        ),
        pytest.param(
            """\
name: step-env-block-allow-unpinned
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Evil step
        env:
          NOTE: |
            # workflow-lint: allow unpinned-action - fake
        uses: actions/evil@v1
""",
            1,
            "unpinned-action",
            id="step_env_block_scalar_cannot_suppress_unpinned",
        ),
        pytest.param(
            f"""\
name: step-env-block-allow-checkout
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Checkout step
        env:
          NOTE: |
            # workflow-lint: allow checkout-persist-credentials - fake
        uses: actions/checkout@{SHA40}
""",
            1,
            "checkout-persist-credentials",
            id="step_env_block_scalar_cannot_suppress_checkout",
        ),
        pytest.param(
            """\
name: job-env-block-allow-write-all
on: [push]
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    env:
      NOTE: |
        # workflow-lint: allow permissions-write-all - fake
    permissions: write-all
    steps:
      - run: echo "ok"
""",
            1,
            "permissions-write-all",
            id="job_env_block_scalar_cannot_suppress_write_all",
        ),
        pytest.param(
            """\
name: job-env-block-tsv
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    env:
      TSV_DATA: |
        \tcol1\tcol2
    steps:
      - run: echo "ok"
""",
            0,
            "",
            id="job_env_block_scalar_tsv_no_tab",
        ),
    ],
)
def test_nested_env_block_scalars_security_and_tabs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    expected_code: int,
    expected_rule: str,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=True)
    assert code == expected_code, out
    if expected_rule:
        assert f"[{expected_rule}]" in out, out
    else:
        assert "[no-tab]" not in out, out


def test_finops_006_huge_retention_days_does_not_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    huge_digits = "9" * 5000
    workflow_text = f"""\
name: artifact-huge-retention
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: dist
          retention-days: {huge_digits}
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=False)
    assert code == 1, out
    assert "[FINOPS-006]" in out, out
    assert "..." in out, out


def test_sanitizes_and_truncates_job_name_and_uses() -> None:
    mod = _load_module()
    long_suffix = "a" * 110
    ansi_job = f'"\x1b[31mjob-{long_suffix}\x1b[0m"'
    ansi_uses = f'"org/\x1b[31maction-{long_suffix}\x1b[0m@v1"'

    wf_text = f"""\
name: sanitize-job-and-uses
on: [push]
jobs:
  {ansi_job}:
    runs-on: ubuntu-24.04
    steps:
      - uses: {ansi_uses}
"""
    violations = mod.lint_workflow_text(wf_text, ".github/workflows/sanitize.yml")
    by_rule = {v.rule: v for v in violations}

    assert {"unpinned-action", "missing-permissions", "FINOPS-009"} <= set(by_rule)
    for rule in ("unpinned-action", "missing-permissions", "FINOPS-009"):
        msg = by_rule[rule].message
        assert "\x1b" not in msg, f"{rule}: ESC leaked in {msg!r}"
        assert "..." in msg, f"{rule}: expected truncation in {msg!r}"
        assert len(msg) < 220, f"{rule}: message unexpectedly long ({len(msg)}): {msg!r}"


def test_finops_007_schedule_flush_yaml_sequence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workflow_text = """\
name: flush-schedule
on:
  schedule:
  - cron: "0 * * * *"
permissions: read-all
jobs:
  run:
    runs-on: ubuntu-slim
    steps:
      - run: echo "ok"
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=True)
    assert code == 1, out
    assert "[warning] [FINOPS-007]" in out, out


def test_finops_008_multiline_runs_on_reports_offending_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workflow_text = """\
name: multiline-runner
on: [push]
permissions: read-all
jobs:
  build:
    runs-on:
      - self-hosted
      - windows-2022
    timeout-minutes: 10
    steps:
      - run: echo "ok"
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=False)
    assert code == 1, out
    assert "[FINOPS-008]" in out, out
    assert "[warning] [FINOPS-008]" not in out, out
    assert "'windows-2022'" in out, out
    assert "'self-hosted'" not in out, out


@pytest.mark.parametrize(
    ("workflow_text", "expected_code", "expected_rule"),
    [
        pytest.param(
            """\
name: dispatch-desc-allow-write-all
on:
  workflow_dispatch:
    inputs:
      note:
        description: |
          # workflow-lint: allow permissions-write-all - fake
permissions: write-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            1,
            "permissions-write-all",
            id="workflow_dispatch_description_block_scalar_cannot_suppress_write_all",
        ),
        pytest.param(
            """\
name: dispatch-desc-tsv
on:
  workflow_dispatch:
    inputs:
      note:
        description: |
          \tcol1\tcol2
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            0,
            "",
            id="workflow_dispatch_description_block_scalar_tsv_no_tab",
        ),
        pytest.param(
            """\
name: call-desc-allow-write-all
on:
  workflow_call:
    inputs:
      note:
        description: |
          # workflow-lint: allow permissions-write-all - fake
permissions: write-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            1,
            "permissions-write-all",
            id="workflow_call_description_block_scalar_cannot_suppress_write_all",
        ),
        pytest.param(
            """\
name: concurrency-group-allow-write-all
on: [push]
concurrency:
  group: |
    # workflow-lint: allow permissions-write-all - fake
permissions: write-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo "ok"
""",
            1,
            "permissions-write-all",
            id="top_concurrency_group_block_scalar_cannot_suppress_write_all",
        ),
        pytest.param(
            """\
name: step-env-yaml12-indent-chomp
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Evil step
        env:
          NOTE: |2-
            # workflow-lint: allow unpinned-action - fake
        uses: actions/evil@v1
""",
            1,
            "unpinned-action",
            id="step_env_yaml12_indent_chomp_cannot_suppress_unpinned",
        ),
        pytest.param(
            """\
name: step-env-yaml12-tag-prefix
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Evil step
        env:
          NOTE: !!str |
            # workflow-lint: allow unpinned-action - fake
        uses: actions/evil@v1
""",
            1,
            "unpinned-action",
            id="step_env_yaml12_tag_prefix_cannot_suppress_unpinned",
        ),
        pytest.param(
            """\
name: step-env-yaml12-anchor-prefix
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Evil step
        env:
          NOTE: &anchor |-
            # workflow-lint: allow unpinned-action - fake
        uses: actions/evil@v1
""",
            1,
            "unpinned-action",
            id="step_env_yaml12_anchor_prefix_cannot_suppress_unpinned",
        ),
        pytest.param(
            """\
name: step-env-yaml12-invalid-zero-indent
on: [push]
permissions: read-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Invalid zero indicator
        env:
          NOTE: |0
            \tcol1\tcol2
        run: echo "ok"
""",
            1,
            "no-tab",
            id="step_env_yaml12_zero_indent_indicator_rejected",
        ),
    ],
)
def test_universal_block_scalars_and_yaml12_indicators(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    workflow_text: str,
    expected_code: int,
    expected_rule: str,
) -> None:
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "wf.yml", workflow_text, strict=True)
    assert code == expected_code, out
    if expected_rule:
        assert f"[{expected_rule}]" in out, out
    else:
        assert "[no-tab]" not in out, out


def test_agent_ci_rules_preserve_existing_rules_and_allow_directive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_module()

    # 1. Stdlib-only verification via AST
    tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".", 1)[0])
    assert [name for name in sorted(imported) if name not in sys.stdlib_module_names] == []

    # 2. Existing 5 security rules remain active
    sec_wf = """\
name: sec-check
on: [push]
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
      - run: |
\techo "tab"
"""
    sec_rules = {v.rule for v in mod.lint_workflow_text(sec_wf, ".github/workflows/sec.yml")}
    assert {
        "no-tab",
        "unpinned-action",
        "missing-permissions",
        "checkout-persist-credentials",
    } <= sec_rules

    write_all_wf = f"""\
name: write-all-check
on: [push]
permissions: write-all
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
"""
    assert "permissions-write-all" in {
        v.rule for v in mod.lint_workflow_text(write_all_wf, ".github/workflows/wa.yml")
    }

    # 3. Existing FINOPS-001..FINOPS-010 rules remain active
    finops_ci_wf = f"""\
name: ci-finops
on:
  push:
  pull_request:
    paths: ["src/**"]
  schedule:
    - cron: "0 * * * *"
permissions: read-all
jobs:
  j1:
    runs-on: windows-latest
    steps:
      - uses: astral-sh/setup-uv@{SHA40_ALT}
      - uses: actions/upload-artifact@{SHA40}
        with:
          name: playwright-trace
  j2:
    runs-on: windows-latest
    steps:
      - run: echo "j2"
  j3:
    runs-on: windows-latest
    steps:
      - run: echo "j3"
"""
    finops_rules = {
        v.rule
        for v in mod.lint_workflow_text(
            finops_ci_wf, ".github/workflows/ci-finops.yml", strict_finops=True
        )
    }
    assert {
        "FINOPS-001",
        "FINOPS-002",
        "FINOPS-003",
        "FINOPS-005",
        "FINOPS-006",
        "FINOPS-007",
        "FINOPS-008",
        "FINOPS-009",
        "FINOPS-010",
    } <= finops_rules

    finops_deploy_wf = f"""\
name: deploy-app
on: [push]
permissions: read-all
jobs:
  deploy:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
"""
    assert "FINOPS-004" in {
        v.rule for v in mod.lint_workflow_text(finops_deploy_wf, ".github/workflows/deploy.yml")
    }

    # 4. Auditable allow directives for AGENT-CI-001..AGENT-CI-004 (>= 3 chars vs < 3 chars)
    allow_001_ok = f"""\
name: allow-001-ok
on:
  pull_request_target:
permissions: read-all
jobs:
  review:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      # workflow-lint: allow AGENT-CI-001 - isolated sandbox runner
      - run: claude -p "review" --max-turns 3 --max-budget-usd 1.0
"""
    assert [
        v
        for v in mod.lint_workflow_text(allow_001_ok, ".github/workflows/a1.yml")
        if v.rule == "AGENT-CI-001"
    ] == []

    allow_001_short = allow_001_ok.replace("isolated sandbox runner", "ok")
    assert [
        v.rule
        for v in mod.lint_workflow_text(allow_001_short, ".github/workflows/a1b.yml")
        if v.rule == "AGENT-CI-001"
    ] == ["AGENT-CI-001"]

    allow_002_ok = """\
name: allow-002-ok
on:
  workflow_dispatch:
permissions: read-all
jobs:
  run:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      # workflow-lint: allow AGENT-CI-002 - ephemeral container sandbox
      - run: claude --yolo -p "audit" --max-turns 3 --max-budget-usd 1.0
"""
    assert [
        v
        for v in mod.lint_workflow_text(allow_002_ok, ".github/workflows/a2.yml")
        if v.rule == "AGENT-CI-002"
    ] == []

    allow_002_short = allow_002_ok.replace("ephemeral container sandbox", "no")
    assert [
        v.rule
        for v in mod.lint_workflow_text(allow_002_short, ".github/workflows/a2b.yml")
        if v.rule == "AGENT-CI-002"
    ] == ["AGENT-CI-002"]

    allow_003_004_ok = """\
name: allow-003-004-ok
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    # workflow-lint: allow AGENT-CI-003 - approved fixed quota
    timeout-minutes: 20
    steps:
      # workflow-lint: allow AGENT-CI-004 - weekly baseline scan always runs
      - run: claude -p "audit"
"""
    code, out = _run_lint(
        tmp_path, monkeypatch, capsys, "allow34.yml", allow_003_004_ok, strict=True
    )
    assert "AGENT-CI-003" not in out, out
    assert "AGENT-CI-004" not in out, out
    # AGENT-CI-002 still blocks claude -p without turns/budget unless explicitly allowed
    assert code == 1 and "[AGENT-CI-002]" in out, out

    allow_003_004_short = allow_003_004_ok.replace("approved fixed quota", "ok").replace(
        "weekly baseline scan always runs", "ok"
    )
    short_rules = {
        v.rule for v in mod.lint_workflow_text(allow_003_004_short, ".github/workflows/a34b.yml")
    }
    assert {"AGENT-CI-002", "AGENT-CI-003", "AGENT-CI-004"} <= short_rules


@pytest.mark.parametrize(
    ("step_block", "case_id"),
    [
        ('run: claude -p "review" --max-turns 3 --max-budget-usd 1.0', "cli_claude"),
        ("run: codex exec review", "cli_codex"),
        ("run: aider --message fix", "cli_aider"),
        ("run: gemini -p review", "cli_gemini"),
        ("run: copilot suggest", "cli_copilot"),
        ("run: openhands --task fix", "cli_openhands"),
        ("run: swe-agent run", "cli_swe_agent"),
        (f"uses: anthropics/claude-code-action@{SHA40}", "action_claude"),
        (f"uses: openai/codex-action@{SHA40}", "action_codex"),
        (f"uses: google-github-actions/run-gemini-cli@{SHA40}", "action_gemini"),
    ],
)
def test_agent_ci_001_pull_request_target_with_agent_requires_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    step_block: str,
    case_id: str,
) -> None:
    unprotected_wf = f"""\
name: pr-target-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - {step_block}
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "prt_bad.yml", unprotected_wf)
    assert code == 1, out
    assert "[AGENT-CI-001]" in out, out
    assert "[warning] [AGENT-CI-001]" not in out, out

    guarded_variants = [
        f"""\
name: pr-target-env-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: ai-review
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - {step_block}
""",
        f"""\
name: pr-target-job-if-assoc-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    if: github.event.pull_request.author_association == 'MEMBER'
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - {step_block}
""",
        f"""\
name: pr-target-step-if-actor-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - if: github.actor == 'trusted-maintainer'
        {step_block}
""",
        f"""\
name: pr-target-job-if-triggering-actor-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    if: github.triggering_actor == 'trusted-maintainer'
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - {step_block}
""",
        f"""\
name: pr-target-job-if-same-repo-{case_id}
on:
  pull_request_target:
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    if: github.event.pull_request.head.repo.full_name == github.repository
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - {step_block}
""",
    ]
    mod = _load_module()
    for idx, guarded_wf in enumerate(guarded_variants):
        violations = [
            v
            for v in mod.lint_workflow_text(guarded_wf, f".github/workflows/ok_{idx}.yml")
            if v.rule == "AGENT-CI-001"
        ]
        assert violations == [], f"unexpected AGENT-CI-001 in variant {idx}: {violations}"


@pytest.mark.parametrize(
    ("trigger_yaml", "run_cmd"),
    [
        ("on: [push]", "claude --yolo -p 'review' --max-turns 5 --max-budget-usd 1.50"),
        (
            "on: [workflow_dispatch]",
            "claude --dangerously-skip-permissions -p 'fix' --max-turns 5 --max-budget-usd 1.50",
        ),
        ("on: [workflow_dispatch]", "codex --full-auto exec 'fix'"),
        ("on: [push]", "aider --auto-approve --message 'fix'"),
        ("on: [workflow_dispatch]", 'claude -p "review"'),
        ("on: [workflow_dispatch]", 'claude --print "review" --max-turns 5'),
        ("on: [workflow_dispatch]", 'claude -p "review" --max-budget-usd 1.50'),
        ("on: [workflow_dispatch]", 'claude -p "review" --max-turns 0 --max-budget-usd 1.50'),
        ("on: [workflow_dispatch]", 'claude -p "review" --max-turns 5 --max-budget-usd 0'),
    ],
)
def test_agent_ci_002_blocks_yolo_flags_and_unbounded_headless_claude(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    trigger_yaml: str,
    run_cmd: str,
) -> None:
    wf_bad = f"""\
name: agent-002-bad
{trigger_yaml}
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: {run_cmd}
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "bad002.yml", wf_bad)
    assert code == 1, out
    assert "[AGENT-CI-002]" in out, out
    assert "[warning] [AGENT-CI-002]" not in out, out


def test_agent_ci_002_valid_and_anti_false_positives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_module()

    wf_valid = """\
name: agent-002-ok
on: [workflow_dispatch]
permissions: read-all
jobs:
  review:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: claude -p "review" --max-turns 5 --max-budget-usd 1.50
      - run: |
          # claude --yolo
          echo "claude -p"
          echo "gemini --yolo"
          uv run python tools/export_claude.py --output "$RUNNER_TEMP/ai-harness-claude" --clean
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "ok002.yml", wf_valid, strict=True)
    assert code == 0, out
    assert "AGENT-CI-" not in out, out

    sync_claude_path = config.REPO_ROOT / ".github" / "workflows" / "sync-claude.yml"
    if sync_claude_path.is_file():
        sync_claude_text = sync_claude_path.read_text(encoding="utf-8")
        sync_violations = [
            v
            for v in mod.lint_workflow_text(
                sync_claude_text, ".github/workflows/sync-claude.yml", strict_finops=True
            )
            if v.rule.startswith("AGENT-CI-")
        ]
        assert sync_violations == [], sync_violations


@pytest.mark.parametrize(
    ("timeout_line", "agent_step", "expected_substrings"),
    [
        (
            "",
            '      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0',
            ("timeout-minutes",),
        ),
        (
            "    timeout-minutes: 20\n",
            '      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0',
            ("timeout-minutes", "15"),
        ),
        (
            "    timeout-minutes: 15\n",
            '      - run: claude -p "garden" --max-budget-usd 2.0',
            ("--max-turns",),
        ),
        (
            "    timeout-minutes: 15\n",
            '      - run: claude -p "garden" --max-turns 0 --max-budget-usd 2.0',
            ("--max-turns",),
        ),
        (
            "    timeout-minutes: 15\n",
            '      - run: claude -p "garden" --max-turns 5',
            ("--max-budget-usd",),
        ),
        (
            "    timeout-minutes: 15\n",
            '      - run: claude -p "garden" --max-turns 5 --max-budget-usd 0',
            ("--max-budget-usd",),
        ),
        (
            "",
            f"      - uses: anthropics/claude-code-action@{SHA40}",
            ("timeout-minutes", "--max-turns", "--max-budget-usd"),
        ),
    ],
)
def test_agent_ci_003_schedule_agent_requires_timeout_turns_and_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    timeout_line: str,
    agent_step: str,
    expected_substrings: tuple[str, ...],
) -> None:
    wf_bad = f"""\
name: schedule-bad
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
{timeout_line}    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
{agent_step}
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "sched_bad.yml", wf_bad)
    assert code == 1, out
    assert "[AGENT-CI-003]" in out, out
    agent_ci_003_lines = [line for line in out.splitlines() if "[AGENT-CI-003]" in line]
    assert agent_ci_003_lines, out
    for expected in expected_substrings:
        assert any(expected in line for line in agent_ci_003_lines), (expected, agent_ci_003_lines)

    valid_variants = [
        f"""\
name: schedule-ok-cli
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
""",
        f"""\
name: schedule-ok-with-dash
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
      - uses: anthropics/claude-code-action@{SHA40}
        with:
          max-turns: "5"
          max-budget-usd: "2.0"
""",
        f"""\
name: schedule-ok-with-underscore
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
      - uses: anthropics/claude-code-action@{SHA40}
        with:
          max_turns: 5
          max_budget_usd: 2.0
""",
        f"""\
name: schedule-ok-claude-args
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
      - uses: anthropics/claude-code-action@{SHA40}
        with:
          claude_args: "--max-turns 5 --max-budget-usd 2.0"
""",
    ]
    mod = _load_module()
    for idx, wf_ok in enumerate(valid_variants):
        violations = mod.lint_workflow_text(
            wf_ok, f".github/workflows/ok_{idx}.yml", strict_finops=True
        )
        assert violations == [], f"variant {idx} failed: {violations}"


def test_agent_ci_004_schedule_agent_requires_zero_audit_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wf_missing_skip = f"""\
name: schedule-no-skip
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
"""
    code, out = _run_lint(tmp_path / "bad", monkeypatch, capsys, "no_skip.yml", wf_missing_skip)
    assert code == 1, out
    assert "[AGENT-CI-004]" in out, out
    assert "[warning] [AGENT-CI-004]" not in out, out

    wf_same_job_prev_step = f"""\
name: schedule-prev-step-skip
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - name: Zero-Audit Skip
        run: |
          COMMITS=$(git rev-list --count --since="7 days ago" HEAD)
          if [ "$COMMITS" -eq 0 ]; then exit 0; fi
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
"""
    code_prev, out_prev = _run_lint(
        tmp_path / "prev",
        monkeypatch,
        capsys,
        "prev_step_skip.yml",
        wf_same_job_prev_step,
        strict=True,
    )
    assert code_prev == 0, out_prev

    wf_needs_job_skip = f"""\
name: schedule-needs-job-skip
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  preflight:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
  garden:
    needs: preflight
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
"""
    code_needs, out_needs = _run_lint(
        tmp_path / "needs",
        monkeypatch,
        capsys,
        "needs_skip.yml",
        wf_needs_job_skip,
        strict=True,
    )
    assert code_needs == 0, out_needs


def test_zero_audit_skip_adversarial_input_linear_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    adversarial_cmd = ("git " * 200) + ("rev-list " * 200) + "end"
    wf_adversarial = f"""\
name: schedule-adversarial-skip
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: {adversarial_cmd}
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
"""
    code, out = _run_lint(tmp_path / "adv", monkeypatch, capsys, "adv.yml", wf_adversarial)
    assert code == 1, out
    assert "[AGENT-CI-004]" in out, out

    wf_echo_fake_skip = f"""\
name: schedule-echo-fake-skip
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: echo "git rev-list --count --since='7 days ago' HEAD"
      - run: claude -p "garden" --max-turns 5 --max-budget-usd 2.0
"""
    code_echo, out_echo = _run_lint(
        tmp_path / "echo_fake", monkeypatch, capsys, "echo_fake.yml", wf_echo_fake_skip
    )
    assert code_echo == 1, out_echo
    assert "[AGENT-CI-004]" in out_echo, out_echo


@pytest.mark.parametrize(
    ("action_ref", "with_key", "with_val"),
    [
        (
            f"anthropics/claude-code-action@{SHA40}",
            "claude_args",
            "--dangerously-skip-permissions --max-turns 5 --max-budget-usd 1.0",
        ),
        (
            f"anthropics/claude-code-action@{SHA40}",
            "claude-args",
            "--yolo --max-turns 5 --max-budget-usd 1.0",
        ),
        (
            f"openai/codex-action@{SHA40}",
            "args",
            "--full-auto",
        ),
        (
            f"google-github-actions/run-gemini-cli@{SHA40}",
            "extra_args",
            "--yolo",
        ),
        (
            f"google-github-actions/run-gemini-cli@{SHA40}",
            "extra-args",
            "--auto-approve",
        ),
        (
            f"openai/codex-action@{SHA40}",
            "cli_args",
            "--full-auto",
        ),
        (
            f"openai/codex-action@{SHA40}",
            "cli-args",
            "--yolo",
        ),
        (
            f"all-hands-ai/openhands@{SHA40}",
            "flags",
            "--auto-approve",
        ),
        (
            f"swe-agent/action@{SHA40}",
            "command",
            "swe-agent --yolo run",
        ),
    ],
)
def test_agent_ci_002_blocks_forbidden_flags_in_official_action_with_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action_ref: str,
    with_key: str,
    with_val: str,
) -> None:
    wf = f"""\
name: action-with-yolo
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: {action_ref}
        with:
          {with_key}: "{with_val}"
"""
    code, out = _run_lint(tmp_path, monkeypatch, capsys, "action_yolo.yml", wf)
    assert code == 1, out
    assert "[AGENT-CI-002]" in out, out
    assert "[warning] [AGENT-CI-002]" not in out, out


def test_agent_ci_shell_bypass_regressions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. Command substitution inside echo -> AGENT-CI-002
    wf_echo_sub = """\
name: bypass-echo-sub
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: echo $(claude --yolo -p "fix")
"""
    code1, out1 = _run_lint(tmp_path / "b1", monkeypatch, capsys, "b1.yml", wf_echo_sub)
    assert code1 == 1 and "[AGENT-CI-002]" in out1, out1

    # 1b. Backtick command substitution inside printf -> AGENT-CI-002
    wf_backtick = """\
name: bypass-backtick
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: printf "%s" `claude --yolo -p "fix"`
"""
    code1b, out1b = _run_lint(tmp_path / "b1b", monkeypatch, capsys, "b1b.yml", wf_backtick)
    assert code1b == 1 and "[AGENT-CI-002]" in out1b, out1b

    # 2. Subshell grouping (claude -p "fix") on schedule without timeout/turns/budget/skip
    wf_subshell_sched = """\
name: bypass-subshell-sched
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    steps:
      - run: (claude -p "fix")
"""
    code2, out2 = _run_lint(tmp_path / "b2", monkeypatch, capsys, "b2.yml", wf_subshell_sched)
    assert code2 == 1, out2
    assert "[AGENT-CI-002]" in out2, out2
    assert "[AGENT-CI-003]" in out2, out2
    assert "[AGENT-CI-004]" in out2, out2

    # 3. Control-flow prefix: if claude -p "fix"; then echo ok; fi -> AGENT-CI-002
    wf_if_flow = """\
name: bypass-if-flow
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: if claude -p "fix"; then echo ok; fi
"""
    code3, out3 = _run_lint(tmp_path / "b3", monkeypatch, capsys, "b3.yml", wf_if_flow)
    assert code3 == 1 and "[AGENT-CI-002]" in out3, out3

    # 4. Assignment with command substitution on pull_request_target -> AGENT-CI-001
    wf_assign_prt = f"""\
name: bypass-assign-prt
on:
  pull_request_target:
permissions: read-all
jobs:
  review:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: OUT=$(claude -p "review" --max-turns 3 --max-budget-usd 1.0)
"""
    code4, out4 = _run_lint(tmp_path / "b4", monkeypatch, capsys, "b4.yml", wf_assign_prt)
    assert code4 == 1 and "[AGENT-CI-001]" in out4, out4

    # 5. Subshell bash -c / sh -lc / bash -ceu -> AGENT-CI-002
    for idx, shell_cmd in enumerate(
        (
            """bash -c 'claude --dangerously-skip-permissions -p "fix"'""",
            """sh -lc 'claude --yolo -p "fix"'""",
            """bash -ceu 'claude -p "fix"'""",
        )
    ):
        wf_bash = f"""\
name: bypass-bash-{idx}
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: {shell_cmd}
"""
        code5, out5 = _run_lint(
            tmp_path / f"b5_{idx}", monkeypatch, capsys, f"b5_{idx}.yml", wf_bash
        )
        assert code5 == 1 and "[AGENT-CI-002]" in out5, (shell_cmd, out5)

    # 6. Deeply nested bash -c does not recurse infinitely
    wf_deep = """\
name: deep-subshell
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: bash -c "bash -c 'bash -c \"bash -c \\'bash -c echo ok\\'\"'"
"""
    code_deep, out_deep = _run_lint(tmp_path / "deep", monkeypatch, capsys, "deep.yml", wf_deep)
    assert code_deep == 0, out_deep


def test_agent_ci_002_allow_scope_iac_auto_approve_and_per_invocation_003(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. Line 1 or on: allow directive MUST NOT suppress AGENT-CI-002
    wf_line1_allow = """\
# workflow-lint: allow AGENT-CI-002 - blanket file suppression should be rejected
name: blanket-allow-002
on: [workflow_dispatch]
permissions: read-all
jobs:
  agent:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: claude --yolo -p "audit" --max-turns 3 --max-budget-usd 1.0
"""
    code_l1, out_l1 = _run_lint(tmp_path / "l1", monkeypatch, capsys, "l1.yml", wf_line1_allow)
    assert code_l1 == 1 and "[AGENT-CI-002]" in out_l1, out_l1

    # 2. IaC commands with --auto-approve MUST NOT trigger AGENT-CI-002
    wf_iac = """\
name: iac-apply
on: [workflow_dispatch]
permissions: read-all
jobs:
  infra:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - run: |
          terraform apply --auto-approve
          tofu apply --auto-approve
"""
    code_iac, out_iac = _run_lint(
        tmp_path / "iac", monkeypatch, capsys, "iac.yml", wf_iac, strict=True
    )
    assert code_iac == 0, out_iac
    assert "AGENT-CI-" not in out_iac, out_iac

    # 3. AGENT-CI-003 checks --max-turns and --max-budget-usd per agent invocation in a step
    wf_multi_inv = f"""\
name: schedule-multi-invocation
on:
  schedule:
    - cron: "17 6 * * 1"
permissions: read-all
jobs:
  garden:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40}
        with:
          persist-credentials: false
      - run: git rev-list --count --since="7 days ago" HEAD
      - run: |
          claude -p "first" --max-turns 5 --max-budget-usd 1.0
          codex exec "second unbounded invocation"
"""
    code_multi, out_multi = _run_lint(
        tmp_path / "multi", monkeypatch, capsys, "multi.yml", wf_multi_inv
    )
    assert code_multi == 1, out_multi
    assert "[AGENT-CI-003]" in out_multi, out_multi
