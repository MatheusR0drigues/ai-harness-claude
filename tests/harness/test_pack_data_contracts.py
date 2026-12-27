"""Tests for the data-contracts pack and static data-contracts-sanity gate."""

from __future__ import annotations

import ast
import hashlib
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
PACK_DIR = REPO_ROOT / "harness" / "packs" / "data-contracts"
SCRIPT_PATH = PACK_DIR / "scripts" / "check_data_contracts.py"


class _DataContractsModule(Protocol):
    def check_odcs_text(self, text: str, filename: str) -> list[tuple[int, str]]: ...

    def check_hybrid_contract(self, path: Path, root: Path) -> list[str]: ...

    def check_paths(self, root: Path, paths: Iterable[Path] | None = None) -> list[str]: ...

    def main(self, argv: Sequence[str] | None = None) -> int: ...


def _load_contracts_mod() -> _DataContractsModule:
    assert SCRIPT_PATH.is_file(), f"missing script: {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("check_data_contracts", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_data_contracts"] = module
    spec.loader.exec_module(module)
    return cast(_DataContractsModule, module)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _lf_sha256_bytes(raw: bytes) -> str:
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(normalized).hexdigest()


def test_data_contracts_pack_manifest_and_gate_metadata() -> None:
    pack = config.load_pack(REPO_ROOT, "data-contracts")

    assert pack.name == "data-contracts"
    assert pack.rules == ("rules/data-contracts.md",)
    assert pack.skills == ("data-contracts-odcs", "schema-drift-gatekeeper")
    assert pack.recommended_mcps == ("databricks-devhub-docs", "databricks-unity-gateway")

    assert len(pack.gates) == 1
    gate = pack.gates[0]
    assert gate.name == "data-contracts-sanity"
    assert gate.fast is True
    assert gate.group == "stack"
    assert gate.timeout == 120
    assert gate.requires_glob == "contracts/**/*,schemas/**/*,**/*odcs*.y*ml,**/datacontract*.y*ml"
    assert gate.command == (
        "python",
        "harness/packs/data-contracts/scripts/check_data_contracts.py",
    )
    assert gate.hint.strip()
    assert SCRIPT_PATH.is_file()

    structure_errors = [
        err for err in check_structure.check_packs(REPO_ROOT) if "data-contracts" in err
    ]
    assert structure_errors == []


def test_odcs_v3_valid_and_invalid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_contracts_mod()

    valid_odcs = (
        "apiVersion: v3.2.0\n"
        "kind: DataContract\n"
        "id: orders-silver-v1\n"
        "version: 1.2.3\n"
        "schema:\n"
        "  - name: orders\n"
        "    properties:\n"
        "      - name: order_id\n"
        "        logicalType: string\n"
        "        physicalType: STRING\n"
    )
    assert mod.check_odcs_text(valid_odcs, "contracts/orders.odcs.yaml") == []

    valid_prerelease = (
        "apiVersion: v3.2.0\n"
        "kind: DataContract\n"
        "id: payments-gold\n"
        "version: 1.2.3-rc.1\n"
        "schema:\n"
        "  - name: payments\n"
        "    properties:\n"
        "      - name: payment_id\n"
        "        physicalType: BIGINT\n"
    )
    assert mod.check_odcs_text(valid_prerelease, "schemas/payments.datacontract.yml") == []

    valid_root = tmp_path / "valid_odcs"
    _write(valid_root / "contracts" / "orders.odcs.yaml", "\ufeff" + valid_odcs)
    _write(valid_root / "datacontract.yml", valid_prerelease)
    assert mod.main(["--root", str(valid_root)]) == 0
    assert "DATA CONTRACTS SANITY CHECK PASSED" in capsys.readouterr().out

    # Missing required top-level fields: apiVersion, kind, id, version
    missing_fields = (
        "apiVersion: v3.2.0\n"
        "schema:\n"
        "  - name: t\n"
        "    properties:\n"
        "      - name: col_a\n"
        "        logicalType: integer\n"
    )
    missing_findings = mod.check_odcs_text(missing_fields, "contracts/missing.odcs.yaml")
    assert len(missing_findings) >= 3

    missing_api = (
        "kind: DataContract\n"
        "id: no-api\n"
        "version: 1.0.0\n"
        "schema:\n"
        "  - name: t\n"
        "    properties:\n"
        "      - name: col_a\n"
        "        logicalType: integer\n"
    )
    assert mod.check_odcs_text(missing_api, "contracts/no_api.odcs.yaml") != []

    # Invalid SemVer versions: v1, 1.2
    for bad_ver in ("v1", "1.2"):
        bad_semver_yaml = (
            "apiVersion: v3.2.0\n"
            "kind: DataContract\n"
            "id: bad-ver\n"
            f"version: {bad_ver}\n"
            "schema:\n"
            "  - name: t\n"
            "    properties:\n"
            "      - name: id\n"
            "        logicalType: string\n"
        )
        ver_findings = mod.check_odcs_text(bad_semver_yaml, "contracts/bad_ver.odcs.yaml")
        assert len(ver_findings) >= 1

    # Missing schema or schema without typed property
    no_schema_yaml = "apiVersion: v3.2.0\nkind: DataContract\nid: no-schema\nversion: 1.0.0\n"
    assert len(mod.check_odcs_text(no_schema_yaml, "contracts/no_schema.odcs.yaml")) >= 1

    untyped_schema_yaml = (
        "apiVersion: v3.2.0\n"
        "kind: DataContract\n"
        "id: untyped\n"
        "version: 1.0.0\n"
        "schema:\n"
        "  - name: orders\n"
        "    properties:\n"
        "      - name: order_id\n"
    )
    assert len(mod.check_odcs_text(untyped_schema_yaml, "contracts/untyped.odcs.yaml")) >= 1

    bad_root = tmp_path / "bad_odcs"
    _write(bad_root / "contracts" / "broken.odcs.yaml", untyped_schema_yaml)
    assert mod.main(["--root", str(bad_root)]) == 1
    err = capsys.readouterr().err
    assert "contracts/broken.odcs.yaml" in err


def test_openapi_excluded_without_false_positive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_contracts_mod()

    _write(
        tmp_path / "contracts" / "openapi.yaml",
        "openapi: 3.1.0\ninfo:\n  title: Orders API\n  version: 1.0.0\npaths: {}\n",
    )
    _write(
        tmp_path / "schemas" / "openapi.yml",
        "openapi: 3.1.0\ninfo:\n  title: Payments API\n  version: 2.0.0\npaths: {}\n",
    )
    _write(
        tmp_path / "contracts" / "spec.yaml",
        'swagger: "2.0"\ninfo:\n  title: Legacy API\n  version: "1.0"\npaths: {}\n',
    )

    assert mod.main(["--root", str(tmp_path)]) == 0
    assert "DATA CONTRACTS SANITY CHECK PASSED" in capsys.readouterr().out


def test_hybrid_contracts_cross_refs_traversal_and_sha256(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_contracts_mod()

    # Valid hybrid contracts (.md, .yaml, .json) with valid local cross-refs and LF/CRLF sha256
    valid_root = tmp_path / "hybrid_ok"
    _write(
        valid_root / "contracts" / "base_types.yaml",
        "semantic:\n  name: base-types\n  version: 1.0.0\n",
    )
    ontology_yaml_bytes = (
        b"ontology: sales\r\n"
        b"version: 2.1.0\r\n"
        b"entities:\r\n"
        b"  - name: Order\r\n"
        b"    ref: ./base_types.yaml\r\n"
        b"    source: base_types.yaml\r\n"
    )
    ontology_path = valid_root / "contracts" / "ontology.yaml"
    ontology_path.parent.mkdir(parents=True, exist_ok=True)
    ontology_path.write_bytes(ontology_yaml_bytes)

    lf_digest = _lf_sha256_bytes(ontology_yaml_bytes.replace(b"\r\n", b"\n"))
    _write(
        valid_root / "contracts" / "ontology.yaml.sha256",
        f"{lf_digest}  contracts/ontology.yaml\n",
    )
    _write(
        valid_root / "contracts" / "semantic_layer.md",
        "---\n"
        "semantic: revenue-metrics\n"
        "version: 1.0.0-alpha.1\n"
        "---\n"
        "# Camada Semantica de Receita\n\n"
        "Veja [ontologia](ontology.yaml) e [docs externos](https://example.invalid/docs).\n",
    )
    _write(
        valid_root / "contracts" / "metrics.json",
        "{\n"
        '  "semantic": "kpi-catalog",\n'
        '  "version": "1.4.0",\n'
        '  "$ref": "./base_types.yaml"\n'
        "}\n",
    )

    assert mod.main(["--root", str(valid_root)]) == 0
    assert "DATA CONTRACTS SANITY CHECK PASSED" in capsys.readouterr().out

    # Invalid SemVer in hybrid contract (.md, .yaml, .json)
    bad_ver_root = tmp_path / "hybrid_bad_ver"
    _write(
        bad_ver_root / "contracts" / "bad_ontology.yaml",
        "ontology: sales\nversion: v2.1\n",
    )
    assert (
        mod.check_hybrid_contract(bad_ver_root / "contracts" / "bad_ontology.yaml", bad_ver_root)
        != []
    )
    _write(
        bad_ver_root / "contracts" / "bad_md.md",
        "---\nsemantic: sales\nversion: 1.2\n---\n# Ontologia\n",
    )
    assert mod.check_hybrid_contract(bad_ver_root / "contracts" / "bad_md.md", bad_ver_root) != []

    # Missing header when version/metadata or sidecar is declared
    no_header_root = tmp_path / "hybrid_no_header"
    no_hdr_file = _write(no_header_root / "contracts" / "plain.md", "Apenas texto sem titulo.\n")
    no_hdr_digest = _lf_sha256_bytes(no_hdr_file.read_bytes())
    _write(
        no_header_root / "contracts" / "plain.md.sha256",
        f"{no_hdr_digest}  contracts/plain.md\n",
    )
    assert mod.check_hybrid_contract(no_hdr_file, no_header_root) != []

    # Missing local cross-reference
    missing_ref_root = tmp_path / "hybrid_missing_ref"
    _write(
        missing_ref_root / "contracts" / "broken_ref.md",
        "---\nontology: broken\nversion: 1.0.0\n---\n# Broken\n[alvo](missing.yaml)\n",
    )
    assert mod.main(["--root", str(missing_ref_root)]) == 1
    assert "contracts/broken_ref.md" in capsys.readouterr().err

    # Traversal outside root and absolute path blocked
    traversal_root = tmp_path / "hybrid_traversal"
    _write(tmp_path / "outside.yaml", "secret: nope\n")
    _write(
        traversal_root / "contracts" / "escape.yaml",
        "ontology: escape\nversion: 1.0.0\nref: ../../outside.yaml\n",
    )
    assert mod.main(["--root", str(traversal_root)]) == 1
    capsys.readouterr()

    abs_root = tmp_path / "hybrid_abs"
    _write(
        abs_root / "contracts" / "abs.json",
        '{"ontology": "abs", "version": "1.0.0", "$ref": "/etc/passwd"}\n',
    )
    assert mod.main(["--root", str(abs_root)]) == 1
    capsys.readouterr()

    # Symlink escaping root blocked
    sym_root = tmp_path / "hybrid_symlink"
    sym_target = tmp_path / "outside_target.yaml"
    _write(sym_target, "ontology: ext\nversion: 1.0.0\n")
    (sym_root / "contracts").mkdir(parents=True)
    link_path = sym_root / "contracts" / "link.yaml"
    try:
        link_path.symlink_to(sym_target)
    except (OSError, NotImplementedError):
        pass
    else:
        _write(
            sym_root / "contracts" / "consumer.yaml",
            "ontology: consumer\nversion: 1.0.0\nref: ./link.yaml\n",
        )
        assert mod.main(["--root", str(sym_root)]) == 1
        capsys.readouterr()

    # Mismatched SHA-256 sidecar fails
    bad_sha_root = tmp_path / "hybrid_bad_sha"
    _write(
        bad_sha_root / "contracts" / "doc.yaml",
        "ontology: doc\nversion: 1.0.0\n",
    )
    _write(
        bad_sha_root / "contracts" / "doc.yaml.sha256",
        f"{'0' * 64}  contracts/doc.yaml\n",
    )
    assert mod.main(["--root", str(bad_sha_root)]) == 1
    assert "contracts/doc.yaml" in capsys.readouterr().err


def test_data_contracts_fail_closed_and_empty_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_contracts_mod()

    # Empty repository without applicable contracts passes with exit 0
    empty_root = tmp_path / "empty_repo"
    empty_root.mkdir()
    assert mod.main(["--root", str(empty_root)]) == 0
    assert "DATA CONTRACTS SANITY CHECK PASSED" in capsys.readouterr().out

    # Invalid JSON fails closed
    bad_json_root = tmp_path / "bad_json"
    _write(bad_json_root / "contracts" / "broken.json", "{not valid json")
    assert mod.main(["--root", str(bad_json_root)]) == 1
    assert "contracts/broken.json" in capsys.readouterr().err

    # Invalid UTF-8 fails closed
    bad_utf8_root = tmp_path / "bad_utf8"
    (bad_utf8_root / "contracts").mkdir(parents=True)
    (bad_utf8_root / "contracts" / "broken.odcs.yaml").write_bytes(b"\x80\x81\xffbad")
    assert mod.main(["--root", str(bad_utf8_root)]) == 1
    assert "contracts/broken.odcs.yaml" in capsys.readouterr().err

    # Broken YAML syntax (tabs / malformed key) fails closed
    bad_yaml_root = tmp_path / "bad_yaml"
    _write(
        bad_yaml_root / "contracts" / "tabs.odcs.yaml",
        "apiVersion: v3.2.0\n\tkind: DataContract\n",
    )
    assert mod.main(["--root", str(bad_yaml_root)]) == 1
    assert "contracts/tabs.odcs.yaml" in capsys.readouterr().err


def test_data_contracts_stdlib_only_and_performance_500_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_contracts_mod()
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
                if alias.name.split(".")[0] in forbidden_modules:
                    found_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in forbidden_modules:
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

    perf_root = tmp_path / "perf_500_odcs"
    valid_odcs = (
        "apiVersion: v3.2.0\n"
        "kind: DataContract\n"
        "id: contract-item\n"
        "version: 1.0.0\n"
        "schema:\n"
        "  - name: events\n"
        "    properties:\n"
        "      - name: event_id\n"
        "        logicalType: string\n"
    )
    for idx in range(500):
        _write(perf_root / "contracts" / f"c_{idx:03d}.odcs.yaml", valid_odcs)

    started = time.perf_counter()
    code = mod.main(["--root", str(perf_root)])
    elapsed = time.perf_counter() - started
    capsys.readouterr()

    assert code == 0
    assert elapsed < 10.0, f"check_data_contracts took {elapsed:.2f}s for 500 files (limit: 10.0s)"


def test_data_contracts_hardening_outside_dir_symlink_traversal_and_non_odcs_yaml(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_contracts_mod()

    # 1) Empty external directory passed in paths fails closed (exit 1)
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

    # 2) Intermediate symlink before `..` blocked even if decoy file exists inside repo
    outside_deep = tmp_path / "outside" / "deep"
    outside_deep.mkdir(parents=True)
    _write(tmp_path / "outside" / "secret.yaml", "ontology: outside\nversion: 1.0.0\n")

    sym_repo = tmp_path / "sym_repo"
    (sym_repo / "contracts").mkdir(parents=True)
    _write(sym_repo / "contracts" / "secret.yaml", "ontology: decoy\nversion: 1.0.0\n")
    link_deep = sym_repo / "contracts" / "link_deep"
    try:
        link_deep.symlink_to(outside_deep)
    except (OSError, NotImplementedError):
        pass
    else:
        _write(
            sym_repo / "contracts" / "doc.md",
            "# Contract Doc\n\n[ok](link_deep/../secret.yaml)\n",
        )
        assert mod.main(["--root", str(sym_repo)]) == 1
        err_sym = capsys.readouterr().err.lower()
        assert "symlink" in err_sym

    # 3) Non-ODCS YAML with `apiVersion: v1` under contracts/ is not flagged as invalid ODCS
    svc_repo = tmp_path / "svc_repo"
    _write(
        svc_repo / "contracts" / "service.yaml",
        "apiVersion: v1\nkind: Service\nname: orders-service\n",
    )
    assert mod.main(["--root", str(svc_repo)]) == 0
    assert "DATA CONTRACTS SANITY CHECK PASSED" in capsys.readouterr().out
