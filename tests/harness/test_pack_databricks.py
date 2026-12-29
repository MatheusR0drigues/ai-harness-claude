"""Tests for the databricks pack, rules and static DABs sanity gate (check_dabs_sanity.py)."""

from __future__ import annotations

import ast
import importlib.util
import sys
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol, cast

import check_structure
import config
import pytest

REPO_ROOT = config.REPO_ROOT
PACK_DIR = REPO_ROOT / "harness" / "packs" / "databricks"
RULE_PATH = PACK_DIR / "rules" / "databricks.md"
SCRIPT_PATH = PACK_DIR / "scripts" / "check_dabs_sanity.py"
ADR_PATH = REPO_ROOT / "docs" / "adr" / "0068-databricks-data-ai-first.md"
MAX_RULE_BYTES = 24_000


class _DabsSanityModule(Protocol):
    def check_yaml_text(
        self,
        text: str,
        filename: str,
        *,
        max_autotermination_minutes: int = 60,
    ) -> list[tuple[int, str]]: ...

    def check_paths(
        self,
        root: Path,
        paths: Iterable[Path] | None = None,
        *,
        max_autotermination_minutes: int = 60,
    ) -> list[str]: ...

    def main(self, argv: Sequence[str] | None = None) -> int: ...


def _load_dabs_mod() -> _DabsSanityModule:
    assert SCRIPT_PATH.is_file(), f"missing script: {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("check_dabs_sanity", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_dabs_sanity"] = module
    spec.loader.exec_module(module)
    return cast(_DabsSanityModule, module)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _synthetic_dapi() -> str:
    return "da" + "pi" + "0123456789abcdef0123456789abcdef"


def _synthetic_private_key() -> str:
    return "-----BEGIN " + "PRIVATE KEY-----"


def _synthetic_bearer_header() -> str:
    return "Authori" + "zation: Bearer " + "syn" + "thetic1234567890"


def _synthetic_pw_assignment() -> str:
    return "pass" + 'word: "' + "my_lit_" + 'secret99"'


def _synthetic_token_assignment() -> str:
    return "to" + 'ken: "' + "my_lit_" + 'tokval99"'


def test_databricks_pack_manifest_and_structure() -> None:
    assert "databricks" in config.SUPPORTED_PACKS
    pack = config.load_pack(REPO_ROOT, "databricks")

    assert pack.name == "databricks"
    assert pack.description.strip()
    assert pack.rules == ("rules/databricks.md",)
    assert pack.skills == (
        "dataops-ci-cd",
        "medallion-lakeflow",
        "spark-delta-optimization",
    )
    assert pack.recommended_mcps == ("databricks-devhub-docs", "databricks-unity-gateway")
    assert pack.agents == ()

    assert len(pack.gates) == 1
    gate = pack.gates[0]
    assert gate.name == "dabs-sanity"
    assert gate.fast is True
    assert gate.group == "stack"
    assert gate.timeout == 120
    assert gate.requires_glob == "databricks.yml,resources/**/*.y*ml"
    assert gate.command == ("python", "harness/packs/databricks/scripts/check_dabs_sanity.py")
    assert gate.hint.strip()
    assert SCRIPT_PATH.is_file()

    structure_errors = [
        err for err in check_structure.check_packs(REPO_ROOT) if "databricks" in err
    ]
    assert structure_errors == []


def test_databricks_rule_frontmatter_size_and_nine_domains() -> None:
    assert RULE_PATH.is_file(), f"missing rule: {RULE_PATH}"
    assert len(RULE_PATH.read_bytes()) < MAX_RULE_BYTES

    text = RULE_PATH.read_text(encoding="utf-8")
    assert "\ufeff" not in text
    assert ("{" + "{") not in text

    meta = check_structure.parse_front_matter(text)
    assert meta is not None
    assert check_structure.yaml_problems(text) == []
    assert "paths" in meta
    globs = {
        ln.strip()[2:].strip().strip('"').strip("'")
        for ln in text.splitlines()
        if ln.startswith("  - ")
    }
    expected_globs = {
        "databricks.yml",
        "resources/**/*.yml",
        "resources/**/*.yaml",
        "**/*.py",
        "**/*.sql",
    }
    assert expected_globs <= globs

    leaks = [term for line in text.splitlines() for term in check_structure.find_line_leaks(line)]
    assert leaks == []

    lowered = text.lower()
    required_terms = (
        # 1. Unity Catalog 3 niveis
        "unity catalog",
        "<catalog>.<schema>.<table>",
        # 2. Proibicao de dbfs:/ -> /Volumes/ e /Workspace/
        "dbfs:/",
        "/volumes/",
        "/workspace/",
        # 3. DABs e limpeza SHALLOW CLONE + TTL 7 dias
        "workspace.sync_mode",
        "immutable",
        "fail_on_active_runs",
        "run_as",
        "dynamic_version",
        "shallow clone",
        "drop table if exists",
        "7",
        # 4. Serverless Compute e micro-batch
        "environment_version",
        "pyspark",
        "trigger.availablenow",
        "availablenow=true",
        "1 gib",
        # 5. Secret Scopes
        "secret scope",
        # 6. Terraform grant vs grants
        "databricks_grant",
        "databricks_grants",
        # 7. Lakeflow Connect
        "binlog_format=row",
        "binlog_row_image=full",
        "250",
        "10 mib",
        # 8. System Tables
        "system.billing.usage",
        "system.billing.list_prices",
        "retraction",
        "restatement",
        "system.lakeflow.job_run_timeline",
        "system.lakeflow.pipeline_update_timeline",
        "delete_time is null",
        "system.access",
        # 9. LGPD 4 passos, anti-AES-GCM Parquet, Identity Vault/HMAC, Functional Core & testing
        "delete",
        "reorg table",
        "apply (purge)",
        "vacuum",
        "aes-gcm",
        "identity vault",
        "hmac",
        "functional core",
        "imperative shell",
        "pyspark.testing",
        "ignorenullable=false",
    )
    missing = [term for term in required_terms if term not in lowered]
    assert missing == [], f"databricks.md missing required normative terms: {missing}"


def test_dabs_sanity_blocks_all_eight_classes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_dabs_mod()

    # Class 1: literal secrets/tokens blocked and never echoed in error output
    dapi = _synthetic_dapi()
    pkey = _synthetic_private_key()
    bearer = _synthetic_bearer_header()
    pw_line = _synthetic_pw_assignment()
    tok_line = _synthetic_token_assignment()
    secret_yaml = (
        f"bundle:\n"
        f"  name: demo\n"
        f"variables:\n"
        f"  pat: {dapi}\n"
        f"  key: {pkey}\n"
        f"  auth: {bearer}\n"
        f"  {pw_line}\n"
        f"  {tok_line}\n"
    )
    secret_findings = mod.check_yaml_text(secret_yaml, "databricks.yml")
    assert len(secret_findings) >= 5

    _write(tmp_path / "databricks.yml", secret_yaml)
    code = mod.main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 1
    assert "databricks.yml:" in captured.err
    for leaked in (
        dapi,
        pkey,
        "syn" + "thetic1234567890",
        "my_lit_" + "secret99",
        "my_lit_" + "tokval99",
    ):
        assert leaked not in combined

    # Class 2 & 3: pyspark in dependencies + Serverless environment missing/empty version
    env_yaml = (
        "resources:\n"
        "  jobs:\n"
        "    etl:\n"
        "      environments:\n"
        "        - environment_key: default\n"
        "          spec:\n"
        "            dependencies:\n"
        "              - pyspark==3.5.0\n"
        "        - environment_key: empty_ver\n"
        "          spec:\n"
        '            environment_version: ""\n'
        "            dependencies:\n"
        "              - numpy==2.1.0\n"
    )
    env_findings = mod.check_yaml_text(env_yaml, "resources/envs.yml")
    assert len(env_findings) >= 3
    assert any("pyspark" in msg.lower() for _, msg in env_findings)
    assert any("environment_version" in msg.lower() for _, msg in env_findings)

    # Class 4: spark_python_task and python_wheel_task without environment_key or cluster
    tasks_yaml = (
        "resources:\n"
        "  jobs:\n"
        "    missing_compute:\n"
        "      tasks:\n"
        "        - task_key: py_task\n"
        "          spark_python_task:\n"
        "            python_file: src/main.py\n"
        "        - task_key: whl_task\n"
        "          python_wheel_task:\n"
        "            package_name: etl_pkg\n"
    )
    task_findings = mod.check_yaml_text(tasks_yaml, "resources/tasks.yml")
    assert len(task_findings) == 2

    # Class 5: dbfs:/ and dbfs:/mnt/... paths
    dbfs_yaml = (
        "resources:\n"
        "  jobs:\n"
        "    legacy_paths:\n"
        "      tasks:\n"
        "        - task_key: run_py\n"
        "          environment_key: default\n"
        "          spark_python_task:\n"
        "            python_file: dbfs:/scripts/job.py\n"
        "            parameters:\n"
        "              - dbfs:/mnt/raw/orders\n"
    )
    dbfs_findings = mod.check_yaml_text(dbfs_yaml, "resources/dbfs.yml")
    assert len(dbfs_findings) == 2

    # Class 6: initial_manage_principal: users
    acl_yaml = "resources:\n  pipelines:\n    medallion:\n      initial_manage_principal: users\n"
    acl_findings = mod.check_yaml_text(acl_yaml, "resources/acl.yml")
    assert len(acl_findings) == 1

    # Class 7: new_cluster and job_clusters FinOps bounds and --max-autotermination-minutes
    bad_clusters_yaml = (
        "resources:\n"
        "  jobs:\n"
        "    finops_bad:\n"
        "      job_clusters:\n"
        "        - job_cluster_key: jc_missing\n"
        "          new_cluster:\n"
        '            spark_version: "15.4.x-scala2.12"\n'
        "        - job_cluster_key: jc_zero\n"
        "          new_cluster:\n"
        '            policy_id: "pol-corp"\n'
        "            autotermination_minutes: 0\n"
        "        - job_cluster_key: jc_high\n"
        "          new_cluster:\n"
        '            policy_id: "pol-corp"\n'
        "            autotermination_minutes: 90\n"
        "      tasks:\n"
        "        - task_key: t1\n"
        "          new_cluster:\n"
        '            spark_version: "15.4.x-scala2.12"\n'
    )
    cluster_findings = mod.check_yaml_text(bad_clusters_yaml, "resources/clusters.yml")
    assert len(cluster_findings) == 4

    cli_cluster_root = tmp_path / "cli_limit"
    _write(
        cli_cluster_root / "databricks.yml",
        "bundle:\n"
        "  name: finops\n"
        "resources:\n"
        "  jobs:\n"
        "    bounded:\n"
        "      tasks:\n"
        "        - task_key: t1\n"
        "          new_cluster:\n"
        "            autotermination_minutes: 45\n"
        "          spark_python_task:\n"
        "            python_file: src/run.py\n",
    )
    assert mod.main(["--root", str(cli_cluster_root)]) == 0
    capsys.readouterr()
    assert mod.main(["--root", str(cli_cluster_root), "--max-autotermination-minutes", "30"]) == 1
    assert "databricks.yml:" in capsys.readouterr().err

    # Class 8: continuous: true blocked with hint mentioning availableNow / Trigger.AvailableNow
    continuous_yaml = "resources:\n  pipelines:\n    always_on:\n      continuous: true\n"
    continuous_findings = mod.check_yaml_text(continuous_yaml, "resources/pipe.yml")
    assert len(continuous_findings) == 1
    assert "availablenow" in continuous_findings[0][1].lower()


def test_dabs_sanity_allows_clean_configs_and_allow_marker_except_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_dabs_mod()

    # Empty repository without databricks.yml or resources/ passes
    empty_root = tmp_path / "empty_repo"
    empty_root.mkdir()
    assert mod.main(["--root", str(empty_root)]) == 0
    assert "DABS SANITY CHECK PASSED" in capsys.readouterr().out

    # Valid bundle with Serverless, bounded cluster, governed policy_id and ${var.*}
    clean_root = tmp_path / "clean_repo"
    _write(
        clean_root / "databricks.yml",
        "bundle:\n"
        "  name: lakehouse-prod\n"
        "variables:\n"
        "  api_token:\n"
        "    default: ${var.raw_token}\n"
        "  secret_ref: '{" + "{secrets/prod/db_password}" + "}'\n",
    )
    _write(
        clean_root / "resources" / "job.yaml",
        "resources:\n"
        "  jobs:\n"
        "    medallion:\n"
        "      environments:\n"
        "        - environment_key: py311\n"
        "          spec:\n"
        '            environment_version: "2"\n'
        "            dependencies:\n"
        "              - numpy==2.1.0\n"
        "      job_clusters:\n"
        "        - job_cluster_key: governed\n"
        "          new_cluster:\n"
        '            policy_id: "corp-policy-01"\n'
        "      tasks:\n"
        "        - task_key: serverless_task\n"
        "          environment_key: py311\n"
        "          spark_python_task:\n"
        "            python_file: /Workspace/Shared/src/core.py\n"
        "        - task_key: cluster_task\n"
        "          new_cluster:\n"
        "            autotermination_minutes: 30\n"
        "          python_wheel_task:\n"
        "            package_name: lakehouse_core\n",
    )
    assert mod.main(["--root", str(clean_root)]) == 0
    assert "DABS SANITY CHECK PASSED" in capsys.readouterr().out

    # `# dabs-sanity: allow` suppresses non-secret rules
    allowed_non_secret = (
        "resources:\n"
        "  pipelines:\n"
        "    legacy_pipe:\n"
        "      initial_manage_principal: users  # dabs-sanity: allow\n"
        "      continuous: true  # dabs-sanity: allow\n"
        "  jobs:\n"
        "    legacy_job:\n"
        "      environments:\n"
        "        - environment_key: legacy_env  # dabs-sanity: allow\n"
        "          spec:\n"
        "            dependencies:\n"
        "              - pyspark==3.5.0  # dabs-sanity: allow\n"
        "      tasks:\n"
        "        - task_key: legacy_task\n"
        "          new_cluster:  # dabs-sanity: allow\n"
        '            spark_version: "15.4.x-scala2.12"\n'
        "          spark_python_task:\n"
        "            python_file: dbfs:/legacy/run.py  # dabs-sanity: allow\n"
    )
    assert mod.check_yaml_text(allowed_non_secret, "resources/allowed.yml") == []

    # `# dabs-sanity: allow` NEVER suppresses literal secrets/tokens
    dapi = _synthetic_dapi()
    pkey = _synthetic_private_key()
    bearer = _synthetic_bearer_header()
    pw_line = _synthetic_pw_assignment()
    tok_line = _synthetic_token_assignment()
    secret_with_allow = (
        f"variables:\n"
        f"  pat: {dapi}  # dabs-sanity: allow\n"
        f"  key: {pkey}  # dabs-sanity: allow\n"
        f"  auth: {bearer}  # dabs-sanity: allow\n"
        f"  {pw_line}  # dabs-sanity: allow\n"
        f"  {tok_line}  # dabs-sanity: allow\n"
    )
    findings = mod.check_yaml_text(secret_with_allow, "databricks.yml")
    assert len(findings) >= 5


def test_dabs_sanity_ignores_yaml_comments_and_fails_closed(tmp_path: Path) -> None:
    mod = _load_dabs_mod()

    dapi = _synthetic_dapi()
    pkey = _synthetic_private_key()
    bearer = _synthetic_bearer_header()
    pw_line = _synthetic_pw_assignment()
    comments_only = (
        f"# pat: {dapi}\n"
        f"# {pkey}\n"
        f"# {bearer}\n"
        f"# {pw_line}\n"
        "# dependencies:\n"
        "#   - pyspark==3.5.0\n"
        "# environments:\n"
        "#   - environment_key: commented_out\n"
        "# spark_python_task:\n"
        "#   python_file: dbfs:/mnt/ignored\n"
        "# initial_manage_principal: users\n"
        "# new_cluster:\n"
        "#   autotermination_minutes: 0\n"
        "# continuous: true\n"
    )
    assert mod.check_yaml_text(comments_only, "databricks.yml") == []

    comment_root = tmp_path / "comments_repo"
    _write(comment_root / "databricks.yml", comments_only)
    assert mod.main(["--root", str(comment_root)]) == 0

    # Fail-closed on invalid UTF-8
    bad_utf8_root = tmp_path / "bad_utf8"
    bad_utf8_root.mkdir()
    (bad_utf8_root / "databricks.yml").write_bytes(b"\x80\x81\xffinvalid")
    assert mod.main(["--root", str(bad_utf8_root)]) == 1

    # Fail-closed on symlink escaping root
    sym_root = tmp_path / "sym_root"
    (sym_root / "resources").mkdir(parents=True)
    outside = tmp_path / "outside.yml"
    outside.write_text("bundle:\n  name: outside\n", encoding="utf-8")
    escape_link = sym_root / "resources" / "escape.yml"
    try:
        escape_link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pass
    else:
        assert mod.main(["--root", str(sym_root)]) == 1

    # Fail-closed on invalid --max-autotermination-minutes
    assert mod.main(["--root", str(comment_root), "--max-autotermination-minutes", "0"]) in (
        1,
        2,
    )


def test_dabs_sanity_stdlib_only_offline_performance_and_adr_0068(tmp_path: Path) -> None:
    _load_dabs_mod()
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SCRIPT_PATH))

    forbidden_modules = frozenset(
        {
            "yaml",
            "urllib",
            "http",
            "socket",
            "requests",
            "httpx",
            "subprocess",
            "ssl",
            "ftplib",
            "aiohttp",
            "pickle",
        }
    )
    forbidden_calls = frozenset({"eval", "exec"})

    found_imports: list[str] = []
    found_calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg in forbidden_modules:
                    found_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".")[0]
            if root_pkg in forbidden_modules:
                found_imports.append(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
                found_calls.append(node.func.id)
            elif (
                isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "pickle"
            ):
                found_calls.append(f"pickle.{node.func.attr}")

    assert found_imports == []
    assert found_calls == []

    # Offline performance benchmark: 500 valid YAML files under 10.0s
    mod = _load_dabs_mod()
    perf_root = tmp_path / "perf_500"
    _write(perf_root / "databricks.yml", "bundle:\n  name: perf-bundle\n")
    valid_resource = (
        "resources:\n"
        "  jobs:\n"
        "    job_ok:\n"
        "      environments:\n"
        "        - environment_key: py\n"
        "          spec:\n"
        '            environment_version: "2"\n'
        "      tasks:\n"
        "        - task_key: step\n"
        "          environment_key: py\n"
        "          spark_python_task:\n"
        "            python_file: src/step.py\n"
    )
    for idx in range(500):
        _write(perf_root / "resources" / f"job_{idx:03d}.yml", valid_resource)

    started = time.perf_counter()
    code = mod.main(["--root", str(perf_root)])
    elapsed = time.perf_counter() - started

    assert code == 0
    assert elapsed < 10.0, f"check_dabs_sanity took {elapsed:.2f}s for 500 files (limit: 10.0s)"

    # ADR-0068 presence and required cross-references
    assert ADR_PATH.is_file(), f"missing ADR: {ADR_PATH}"
    adr_text = ADR_PATH.read_text(encoding="utf-8")
    for required_ref in ("ADR-0014", "dabs-sanity", "FinOps"):
        assert required_ref in adr_text, f"ADR-0068 missing reference `{required_ref}`"


def test_dabs_sanity_hardening_block_scalar_inline_collections_and_outside_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_dabs_mod()

    k_csec = "client_" + "secret"
    k_tok = "to" + "ken"
    k_pwd = "pass" + "word"
    sec_block = "my_blk_" + "secret01"
    sec_def = "my_def_" + "secret02"
    sec_list = "my_lst_" + "tok03"
    sec_map = "my_map_" + "pwd04"

    bad_yaml = (
        "bundle:\n"
        "  name: hardening-demo\n"
        f"{k_csec}: |  # dabs-sanity: allow\n"
        f"  {sec_block}  # dabs-sanity: allow\n"
        "variables:\n"
        f"  {k_csec}:\n"
        "    default: |\n"
        f"      {sec_def}  # dabs-sanity: allow\n"
        f'  {k_tok}: ["{sec_list}"]  # dabs-sanity: allow\n'
        f'  env: {{ {k_pwd}: "{sec_map}" }}  # dabs-sanity: allow\n'
    )

    findings = mod.check_yaml_text(bad_yaml, "databricks.yml")
    assert len(findings) == 4
    for _, msg in findings:
        for leaked in (sec_block, sec_def, sec_list, sec_map):
            assert leaked not in msg

    bad_root = tmp_path / "bad_secrets"
    _write(bad_root / "databricks.yml", bad_yaml)
    assert mod.main(["--root", str(bad_root)]) == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    for leaked in (sec_block, sec_def, sec_list, sec_map):
        assert leaked not in combined

    # Safe parameterized values in block scalar and inline collections pass
    safe_yaml = (
        "bundle:\n"
        "  name: safe-demo\n"
        f"{k_csec}: |\n"
        "  ${var.client_secret}\n"
        "variables:\n"
        f"  {k_csec}:\n"
        "    default: |\n"
        "      {" + "{secrets/prod/client_secret}" + "}\n"
        f'  {k_tok}: ["${{var.api_token}}", "${{bundle.name}}"]\n'
        f'  env: {{ {k_pwd}: "${{var.db_password}}", APP_ENV: "prod" }}\n'
    )
    assert mod.check_yaml_text(safe_yaml, "databricks.yml") == []

    # Empty external directory passed explicitly fails closed (exit 1)
    repo = tmp_path / "repo"
    repo.mkdir()
    outside_empty = tmp_path / "outside_empty"
    outside_empty.mkdir()

    assert mod.main(["--root", str(repo), str(outside_empty)]) == 1
    err_abs = capsys.readouterr().err.lower()
    assert "outside" in err_abs
    assert "symlink" not in err_abs

    assert mod.main(["--root", str(repo), "../outside_empty"]) == 1
    err_rel = capsys.readouterr().err.lower()
    assert "outside" in err_rel
    assert "symlink" not in err_rel

    # Escaping symlink directory reports symlink escape specifically
    sym_dir = repo / "resources"
    try:
        sym_dir.symlink_to(outside_empty)
    except (OSError, NotImplementedError):
        pass
    else:
        assert mod.main(["--root", str(repo), str(sym_dir)]) == 1
        err_sym = capsys.readouterr().err.lower()
        assert "symlink" in err_sym
